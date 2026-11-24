"""迭代全流程：创建、评审、接取、进展、完成确认、发布、中止。"""

from __future__ import annotations

import sqlite3
from typing import Any

from ..common import ApiError, dump_json, load_json, utcnow
from ..constants import (
    ITERATION_STATUS_LABELS,
    REASON_LABELS,
    REJECT_TYPES,
    REPORT_SECTION_ALIASES,
    REPORT_SECTIONS,
    ROLE_ADMIN,
    ROLE_EXECUTOR,
    ROLE_REVIEWER,
    STAGE_LABELS,
    quadrant_of,
)
from ..database import next_seq
from . import images as image_service
from ..services import memory as memory_service
from .system import system_audit
from ..store import (
    audit,
    get_iteration,
    get_work_item,
    notify,
    notify_admins,
    notify_executor,
    notify_project,
    open_iteration,
)


def _project(conn: sqlite3.Connection, project_id: int) -> sqlite3.Row:
    return conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()


def ensure_executor_present(iteration: sqlite3.Row) -> None:
    """执行主理缺失期间拒绝该迭代的写操作，直到超管指派新主理或中止迭代。"""
    if iteration["executor_missing_at"]:
        raise ApiError(
            "EXECUTOR_MISSING",
            "该迭代的执行主理已缺失，等待超管指派新主理或中止迭代",
            409,
            {"iteration_no": iteration["iteration_no"], "missing_at": iteration["executor_missing_at"]},
        )


def _iteration_items_rows(conn: sqlite3.Connection, iteration_id: int) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM iteration_items WHERE iteration_id = ? ORDER BY position ASC, id ASC",
        (iteration_id,),
    ).fetchall()


def _item_rows(conn: sqlite3.Connection, iteration_id: int) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT wi.*, ii.reason_code, ii.position, ii.is_extra, ii.added_at AS added_to_iteration "
        "FROM iteration_items ii JOIN work_items wi ON wi.item_no = ii.item_no AND wi.iteration_id = ii.iteration_id "
        "WHERE ii.iteration_id = ? ORDER BY ii.position ASC, ii.id ASC",
        (iteration_id,),
    ).fetchall()


def _extras_count(conn: sqlite3.Connection, iteration_id: int) -> int:
    row = conn.execute(
        "SELECT COUNT(*) AS n FROM iteration_items WHERE iteration_id = ? AND is_extra = 1",
        (iteration_id,),
    ).fetchone()
    return int(row["n"])


def _validate_available(conn: sqlite3.Connection, project_id: int, item_nos: list[str]) -> list[sqlite3.Row]:
    if not item_nos:
        raise ApiError("NO_ITEMS", "至少需要 1 条条目", 400)
    if len(set(item_nos)) != len(item_nos):
        raise ApiError("DUPLICATE_ITEMS", "条目清单中存在重复编号", 400)
    rows: list[sqlite3.Row] = []
    blocked: list[dict] = []
    for no in item_nos:
        item = get_work_item(conn, project_id, no)
        if item["status"] != "PENDING" or item["iteration_id"]:
            blocked.append({"item_no": no, "status": item["status"]})
            continue
        rows.append(item)
    if blocked:
        raise ApiError("ITEM_NOT_AVAILABLE", "部分条目不在池内待处理状态", 409, {"blocked": blocked})
    return rows


def _item_incomplete(item: sqlite3.Row) -> bool:
    return not all(str(item[k] or "").strip() for k in ("title", "description", "domain", "acceptance"))


def _quadrant_rank(item: sqlite3.Row) -> int:
    return {"Q1": 0, "Q2": 1, "Q3": 2, "Q4": 3}[quadrant_of(bool(item["importance"]), bool(item["urgency"]))]


def _link_items(conn: sqlite3.Connection, iteration_id: int, items: list[sqlite3.Row],
                reason_code: str | None = None, extra: bool = False, start_position: int = 0) -> None:
    now = utcnow()
    for position, item in enumerate(items, start=start_position):
        conn.execute(
            "INSERT INTO iteration_items(iteration_id, item_no, reason_code, position, is_extra, added_at) "
            "VALUES(?,?,?,?,?,?)",
            (iteration_id, item["item_no"], reason_code, position, 1 if extra else 0, now),
        )
        conn.execute(
            "UPDATE work_items SET iteration_id = ?, updated_at = ? WHERE id = ?",
            (iteration_id, now, item["id"]),
        )


def _new_iteration(conn: sqlite3.Connection, project: sqlite3.Row, principal, creation_path: str,
                   goal_period: str | None, draft_notes: list[dict]) -> sqlite3.Row:
    seq = next_seq(conn, "iterations", project["id"])
    iteration_no = f"IT-{project['project_key']}-{seq:04d}"
    strategy = conn.execute(
        "SELECT COALESCE(MAX(version), 1) AS v FROM strategy_versions WHERE project_id = ?",
        (project["id"],),
    ).fetchone()
    strategy_version = int(strategy["v"])
    now = utcnow()
    conn.execute(
        "INSERT INTO iterations(project_id, iteration_no, seq, revision, status, creation_path, strategy_version, "
        "goal_period, draft_notes, created_by, created_at, updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
        (project["id"], iteration_no, seq, 1, "DRAFT", creation_path, strategy_version, goal_period,
         dump_json(draft_notes), principal.member_id, now, now),
    )
    return get_iteration(conn, project["id"], iteration_no)


def create_manual_iteration(conn: sqlite3.Connection, principal, project: sqlite3.Row, payload: dict) -> sqlite3.Row:
    item_nos = payload.get("item_nos") or []
    if not isinstance(item_nos, list) or not item_nos:
        raise ApiError("NO_ITEMS", "人工创建迭代至少需要选择 1 条条目", 400)
    items = _validate_available(conn, project["id"], [str(n) for n in item_nos])
    iteration = _new_iteration(conn, project, principal, "MANUAL", payload.get("goal_period"), [])
    _link_items(conn, iteration["id"], items)
    audit(conn, project["id"], principal.member_id, "iteration_create", "iteration",
          iteration["iteration_no"], None, {"path": "MANUAL", "items": [i["item_no"] for i in items]})
    return get_iteration(conn, project["id"], iteration["iteration_no"])


def create_agent_draft(conn: sqlite3.Connection, principal, project: sqlite3.Row, payload: dict) -> tuple[sqlite3.Row, list[dict]]:
    explicit = payload.get("item_nos")
    deferred = payload.get("deferred") or []
    deferred_map = {str(d.get("item_no")): (d.get("reason") or "人已决定本轮不做")
                    for d in deferred if isinstance(d, dict) and d.get("item_no")}

    if explicit:
        candidates = _validate_available(conn, project["id"], [str(n) for n in explicit])
    else:
        candidates = conn.execute(
            "SELECT * FROM work_items WHERE project_id = ? AND status = 'PENDING' AND iteration_id IS NULL",
            (project["id"],),
        ).fetchall()
        candidates = list(candidates)

    notes: list[dict] = []
    candidates_sorted = sorted(candidates, key=lambda r: (_quadrant_rank(r), r["created_at"], r["item_no"]))
    eligible: list[sqlite3.Row] = []
    for item in candidates_sorted:
        if item["item_no"] in deferred_map:
            notes.append({"item_no": item["item_no"], "title": item["title"],
                          "reason_code": "DEFERRED", "reason_label": REASON_LABELS["DEFERRED"],
                          "reason": deferred_map[item["item_no"]]})
        elif _item_incomplete(item):
            notes.append({"item_no": item["item_no"], "title": item["title"],
                          "reason_code": "PENDING_INFO", "reason_label": REASON_LABELS["PENDING_INFO"],
                          "reason": "缺少标题、描述、功能域或验收口径"})
        else:
            eligible.append(item)

    selected = eligible

    if not selected:
        raise ApiError("NO_AVAILABLE_ITEMS", "池内没有可用条目，无法创建迭代", 409,
                       {"notes": notes})

    iteration = _new_iteration(conn, project, principal, "AGENT_DRAFT", payload.get("goal_period"), notes)
    _link_items(conn, iteration["id"], selected, reason_code="SELECTED")
    audit(conn, project["id"], principal.member_id, "iteration_create", "iteration",
          iteration["iteration_no"], None,
          {"path": "AGENT_DRAFT", "items": [i["item_no"] for i in selected]})
    return get_iteration(conn, project["id"], iteration["iteration_no"]), []


def add_items_to_iteration(conn: sqlite3.Connection, principal, iteration: sqlite3.Row,
                           item_nos: list[str]) -> sqlite3.Row:
    """草案与待评审阶段把池内待处理条目追加到迭代末尾。

    待评审期间的追加会写入 review_scope_changes，供评审人对照“提交评审后范围变化了什么”。
    已通过之后的追加仍走执行中的计划外条目机制。
    """
    if iteration["status"] not in ("DRAFT", "PENDING_REVIEW"):
        raise ApiError("ITERATION_CLOSED", "仅草案或待评审状态的迭代可以追加池内条目", 409,
                       {"status": iteration["status"]})
    if not (principal.member_id == iteration["created_by"] or principal.is_admin
            or principal.has("requirement_admin")):
        raise ApiError("FORBIDDEN", "只有迭代创建者或项目管理角色可以追加条目", 403)
    item_nos = [str(no).strip() for no in (item_nos or []) if str(no).strip()]
    if not item_nos:
        raise ApiError("NO_ITEMS", "至少需要选择 1 条条目", 400)
    if len(set(item_nos)) != len(item_nos):
        raise ApiError("DUPLICATE_ITEMS", "条目清单中存在重复编号", 400)
    items: list[sqlite3.Row] = []
    blocked: list[dict] = []
    for no in item_nos:
        item = get_work_item(conn, iteration["project_id"], no)
        if item["iteration_id"]:
            other = conn.execute(
                "SELECT iteration_no, status FROM iterations WHERE id = ?", (item["iteration_id"],)
            ).fetchone()
            other_no = other["iteration_no"] if other else str(item["iteration_id"])
            other_status = other["status"] if other else "UNKNOWN"
            raise ApiError(
                "ITEM_ALREADY_IN_ITERATION",
                f"条目 {no} 已属于迭代 {other_no}（{other_status}），同一需求不能同时出现在多个迭代中",
                409,
                {"item_no": no, "iteration_no": other_no, "iteration_status": other_status},
            )
        if item["status"] != "PENDING":
            blocked.append({"item_no": no, "status": item["status"]})
            continue
        items.append(item)
    if blocked:
        raise ApiError("ITEM_NOT_AVAILABLE", "部分条目不在池内待处理状态", 409, {"blocked": blocked})
    start = conn.execute(
        "SELECT COALESCE(MAX(position), -1) + 1 AS p FROM iteration_items WHERE iteration_id = ?",
        (iteration["id"],),
    ).fetchone()["p"]
    reason_code = "DRAFT_ADDED" if iteration["status"] == "DRAFT" else "SCOPE_ADJUSTED"
    _link_items(conn, iteration["id"], items, reason_code=reason_code, start_position=int(start))
    scope_changed = iteration["status"] == "PENDING_REVIEW"
    if scope_changed:
        changes = load_json(iteration["review_scope_changes"], [])
        changes.append({
            "at": utcnow(),
            "by_member_id": principal.member_id,
            "by_name": principal.member["name"],
            "added": [i["item_no"] for i in items],
            "total_after": int(start) + len(items),
        })
        conn.execute(
            "UPDATE iterations SET review_scope_changes = ?, updated_at = ? WHERE id = ?",
            (dump_json(changes), utcnow(), iteration["id"]),
        )
    audit(conn, iteration["project_id"], principal.member_id, "iteration_items_add", "iteration",
          iteration["iteration_no"], None,
          {"items": [i["item_no"] for i in items], "reason_code": reason_code,
           "scope_changed": scope_changed})
    return get_iteration(conn, iteration["project_id"], iteration["iteration_no"])


def submit_review(conn: sqlite3.Connection, principal, iteration: sqlite3.Row) -> sqlite3.Row:
    """提交评审只是机械流转：创建者或项目管理角色可提交，不指定评审人。"""
    if iteration["status"] != "DRAFT":
        raise ApiError("INVALID_ITERATION_STATUS", "只有草案可以提交评审", 409,
                       {"status": iteration["status"]})
    if not (principal.member_id == iteration["created_by"] or principal.is_admin
            or principal.has("requirement_admin")):
        raise ApiError("FORBIDDEN", "只有迭代创建者或项目管理角色可以提交评审", 403)
    now = utcnow()
    conn.execute(
        "UPDATE iterations SET status = 'PENDING_REVIEW', review_conclusion = NULL, review_comment = NULL, "
        "review_reject_type = NULL, review_at = NULL, updated_at = ? WHERE id = ?",
        (now, iteration["id"]),
    )
    audit(conn, iteration["project_id"], principal.member_id, "iteration_submit_review", "iteration",
          iteration["iteration_no"], {"status": "DRAFT"}, {"status": "PENDING_REVIEW"})
    notify_project(conn, iteration["project_id"], "iteration_review_request",
                   f"迭代 {iteration['iteration_no']} 已提交评审",
                   "iteration", iteration["iteration_no"])
    return get_iteration(conn, iteration["project_id"], iteration["iteration_no"])


def review_iteration(conn: sqlite3.Connection, principal, iteration: sqlite3.Row, decision: str,
                     comment: str, reject_type: str | None = None, proxy_confirmed: bool = False,
                     proxy_confirmation_note: str | None = None) -> sqlite3.Row:
    """评审迭代。

    自然人本人评审记为 HUMAN；评审人的 Agent 可代其所属自然人评审，但必须显式提供
    所属自然人的明确确认证据（proxy_confirmed=true 且 proxy_confirmation_note 非空），
    并记为 AGENT_PROXY，便于审计区分「代评审」与「本人点击」。
    """
    if iteration["status"] != "PENDING_REVIEW":
        raise ApiError("INVALID_ITERATION_STATUS", "只有待评审迭代可以评审", 409,
                       {"status": iteration["status"]})
    if decision not in ("APPROVE", "REJECT"):
        raise ApiError("INVALID_DECISION", "评审结论只能是 APPROVE 或 REJECT", 400)
    # 不指定评审人：本项目内具备评审权限的成员（含其 Agent）都可以评审。
    if not (ROLE_REVIEWER in principal.roles or ROLE_ADMIN in principal.roles):
        raise ApiError("FORBIDDEN", "只有具备评审权限的成员可以评审该迭代", 403)
    project = _project(conn, iteration["project_id"])
    acting_human = principal.owner_member_id if principal.is_agent else principal.member_id
    if principal.is_agent:
        if not project["allow_iteration_review_proxy"]:
            raise ApiError(
                "PROJECT_PROXY_REVIEW_DISABLED",
                "本项目未允许 Agent 代评审迭代，需由评审人本人在界面操作",
                403,
                {"setting": "allow_iteration_review_proxy"},
            )
        if proxy_confirmed is not True:
            raise ApiError(
                "REVIEW_CONFIRMATION_REQUIRED",
                "须评审人所属自然人在会话中明确表示评审意见后，Agent 才能代为提交",
                409,
            )
        note = str(proxy_confirmation_note or "").strip()
        if not note:
            raise ApiError("REVIEW_CONFIRMATION_REQUIRED", "代评审须记录所属自然人的明确确认表述", 400)
        mode, agent_member_id, owner_member_id = "AGENT_PROXY", principal.member_id, principal.owner_member_id
    else:
        mode, agent_member_id, owner_member_id, note = "HUMAN", None, None, None
    self_review = bool(acting_human and acting_human == iteration["created_by"])
    if decision == "APPROVE" and self_review and not project["allow_self_review"]:
        raise ApiError(
            "SELF_REVIEW_DISABLED",
            "本项目未允许创建者自评审，创建者本人不能评审通过自己创建的迭代",
            403,
            {"setting": "allow_self_review"},
        )
    now = utcnow()
    if decision == "APPROVE":
        conn.execute(
            "UPDATE iterations SET status = 'APPROVED', review_conclusion = 'APPROVED', review_comment = ?, "
            "review_reject_type = NULL, review_at = ?, review_mode = ?, review_agent_member_id = ?, "
            "review_owner_member_id = ?, review_confirmation_note = ?, reviewed_by_member_id = ?, "
            "updated_at = ? WHERE id = ?",
            (comment or "", now, mode, agent_member_id, owner_member_id, note, acting_human, now, iteration["id"]),
        )
        conn.execute(
            "UPDATE work_items SET status = 'SCHEDULED', updated_at = ? WHERE iteration_id = ? AND status = 'PENDING'",
            (now, iteration["id"]),
        )
        audit(conn, iteration["project_id"], principal.member_id, "iteration_review", "iteration",
              iteration["iteration_no"], {"status": "PENDING_REVIEW"},
              {"status": "APPROVED", "comment": comment or "", "mode": mode,
               "agent_member_id": agent_member_id, "owner_member_id": owner_member_id,
               "note": note, "reviewed_at": now, "reviewed_by_member_id": acting_human,
               "self_review": self_review})
        notify(conn, iteration["project_id"], [iteration["created_by"], iteration["executor_member_id"]],
               "iteration_review_result", f"迭代 {iteration['iteration_no']} 评审通过",
               "iteration", iteration["iteration_no"])
        notify_project(conn, iteration["project_id"], "iteration_status", 
                       f"迭代 {iteration['iteration_no']} 已评审通过，等待接取",
                       "iteration", iteration["iteration_no"])
    else:
        if not reject_type or reject_type not in REJECT_TYPES:
            raise ApiError("REJECT_TYPE_REQUIRED", "驳回须选择驳回类型", 400, {"allowed": REJECT_TYPES})
        if len((comment or "").strip()) < 20:
            raise ApiError("REJECT_COMMENT_TOO_SHORT", "驳回说明至少 20 字", 400)
        conn.execute(
            "UPDATE iterations SET status = 'DRAFT', revision = revision + 1, review_conclusion = 'REJECTED', "
            "review_comment = ?, review_reject_type = ?, review_at = ?, review_mode = ?, "
            "review_agent_member_id = ?, review_owner_member_id = ?, review_confirmation_note = ?, "
            "reviewed_by_member_id = ?, updated_at = ? WHERE id = ?",
            (comment.strip(), reject_type, now, mode, agent_member_id, owner_member_id, note, acting_human, now,
             iteration["id"]),
        )
        audit(conn, iteration["project_id"], principal.member_id, "iteration_review", "iteration",
              iteration["iteration_no"], {"status": "PENDING_REVIEW"},
              {"status": "DRAFT", "reject_type": reject_type, "comment": comment, "mode": mode,
               "agent_member_id": agent_member_id, "owner_member_id": owner_member_id,
               "note": note, "reviewed_at": now, "reviewed_by_member_id": acting_human,
               "self_review": self_review})
        notify(conn, iteration["project_id"], [iteration["created_by"], iteration["executor_member_id"]],
               "iteration_review_result", f"迭代 {iteration['iteration_no']} 被驳回：{reject_type}",
               "iteration", iteration["iteration_no"])
    return get_iteration(conn, iteration["project_id"], iteration["iteration_no"])


def task_pack(conn: sqlite3.Connection, iteration: sqlite3.Row, since: str | None = None) -> dict:
    items = []
    for row in _iteration_items_rows(conn, iteration["id"]):
        item = conn.execute("SELECT * FROM work_items WHERE item_no = ?", (row["item_no"],)).fetchone()
        if not item:
            continue
        items.append({
            "item_no": item["item_no"],
            "title": item["title"],
            "description": item["description"],
            "type": item["type"],
            "domain": item["domain"],
            "acceptance": item["acceptance"],
            "prereq_note": item["prereq_note"],
            "status": item["status"],
            "is_extra": bool(row["is_extra"]),
            "added_at": row["added_at"],
            "images": image_service.images_for(
                conn, iteration["project_id"], "work_item", item["item_no"]
            ),
        })
    new_items = [i for i in items if since and i["added_at"] > since] if since else []
    memories, memory_meta = memory_service.active_memories_for_iteration(conn, iteration)
    return {
        "iteration_no": iteration["iteration_no"],
        "revision": iteration["revision"],
        "goal_period": iteration["goal_period"],
        "status": iteration["status"],
        "stage": iteration["stage"],
        "item_count": len(items),
        "extra_count": sum(1 for i in items if i["is_extra"]),
        "items": items,
        "new_items": new_items,
        "since": since,
        "memories": memories,
        "memory_meta": memory_meta,
        "progress_overview": memory_service.overview_payload(conn, iteration["project_id"]),
    }


def take_iteration(conn: sqlite3.Connection, principal, iteration: sqlite3.Row) -> dict:
    if iteration["status"] == "APPROVED":
        pass
    elif iteration["status"] in ("DEV_DONE", "RELEASED", "ABORTED"):
        raise ApiError("ITERATION_CLOSED", "迭代已研发完成、已发布或已中止，不可接取", 409,
                       {"status": iteration["status"]})
    else:
        raise ApiError("ITERATION_NOT_APPROVED", "迭代尚未评审通过，不可接取", 409,
                       {"status": iteration["status"]})
    running = conn.execute(
        "SELECT iteration_no, status FROM iterations WHERE project_id = ? AND status = 'IN_EXECUTION' "
        "AND id != ? ORDER BY id DESC LIMIT 1",
        (iteration["project_id"], iteration["id"]),
    ).fetchone()
    if running:
        raise ApiError(
            "PROJECT_HAS_RUNNING_ITERATION",
            f"本项目已有迭代在执行（{running['iteration_no']}），同一时间只能有一个执行中迭代；"
            "请先完成或中止该迭代",
            409,
            {"iteration_no": running["iteration_no"], "status": "IN_EXECUTION"},
        )
    owner_id = principal.owner_member_id if principal.is_agent else principal.member_id
    now = utcnow()
    conn.execute(
        "UPDATE iterations SET status = 'IN_EXECUTION', executor_member_id = ?, executor_owner_member_id = ?, "
        "started_at = ?, stage = 'IN_DEV', updated_at = ? WHERE id = ?",
        (principal.member_id, owner_id, now, now, iteration["id"]),
    )
    audit(conn, iteration["project_id"], principal.member_id, "iteration_take", "iteration",
          iteration["iteration_no"], {"status": "APPROVED"},
          {"status": "IN_EXECUTION", "executor_member_id": principal.member_id, "started_at": now})
    notify_project(conn, iteration["project_id"], "iteration_status",
                   f"迭代 {iteration['iteration_no']} 已进入执行中，执行主理：{principal.display_name}",
                   "iteration", iteration["iteration_no"])
    refreshed = get_iteration(conn, iteration["project_id"], iteration["iteration_no"])
    return task_pack(conn, refreshed)


def switch_stage(conn: sqlite3.Connection, principal, iteration: sqlite3.Row, stage: str) -> sqlite3.Row:
    if iteration["status"] != "IN_EXECUTION":
        raise ApiError("ITERATION_CLOSED", "迭代不在执行中，阶段不可编辑", 409, {"status": iteration["status"]})
    ensure_executor_present(iteration)
    if stage != "INTEGRATING":
        raise ApiError("INVALID_STAGE", "阶段只能单向切换到「联调自测」", 400)
    if principal.member_id not in (iteration["executor_member_id"], iteration["executor_owner_member_id"]):
        raise ApiError("FORBIDDEN", "只有执行主理或其所属人可以切换阶段", 403)
    if iteration["stage"] == "INTEGRATING":
        return iteration
    if iteration["stage"] != "IN_DEV":
        raise ApiError("INVALID_STAGE", "只有「开发中」可以切换到「联调自测」", 409,
                       {"stage": iteration["stage"]})
    now = utcnow()
    conn.execute("UPDATE iterations SET stage = ?, updated_at = ? WHERE id = ?", (stage, now, iteration["id"]))
    audit(conn, iteration["project_id"], principal.member_id, "iteration_stage_change", "iteration",
          iteration["iteration_no"], {"stage": iteration["stage"]}, {"stage": stage})
    return get_iteration(conn, iteration["project_id"], iteration["iteration_no"])


def update_progress(conn: sqlite3.Connection, principal, iteration: sqlite3.Row, text: str,
                    expected_updated_at: str | None = None, executor_only: bool = False) -> dict:
    if iteration["status"] != "IN_EXECUTION":
        raise ApiError("ITERATION_CLOSED", "迭代不在执行中，不能写入进展", 409, {"status": iteration["status"]})
    ensure_executor_present(iteration)
    if executor_only and principal.member_id != iteration["executor_member_id"]:
        raise ApiError("NOT_ITERATION_OWNER", "只有本迭代执行主理可以写入进展", 403)
    text = (text or "").strip()
    if not text:
        raise ApiError("MISSING_PROGRESS", "一句话进展不能为空", 400)
    if len(text) > 200:
        raise ApiError("PROGRESS_TOO_LONG", "一句话进展不得超过 200 字", 400)
    if expected_updated_at and (iteration["progress_updated_at"] or "") != expected_updated_at:
        raise ApiError("STALE_PROGRESS", "进展已被更新，请取最新一句后重试", 409,
                       {"latest": iteration["progress_text"], "updated_at": iteration["progress_updated_at"]})
    previous = iteration["progress_text"]
    now = utcnow()
    conn.execute(
        "UPDATE iterations SET progress_text = ?, progress_updated_at = ?, progress_by_member_id = ?, "
        "updated_at = ? WHERE id = ?",
        (text, now, principal.member_id, now, iteration["id"]),
    )
    audit(conn, iteration["project_id"], principal.member_id, "iteration_progress_update", "iteration",
          iteration["iteration_no"], {"progress_text": previous}, {"progress_text": text})
    return {"iteration_no": iteration["iteration_no"], "progress": text, "updated_at": now,
            "previous_progress": previous}


def confirm_completion(conn: sqlite3.Connection, principal, iteration: sqlite3.Row,
                       payload: dict | None = None) -> sqlite3.Row:
    """确认研发完成。

    自然人本人确认记为 HUMAN；执行主理的 Agent 可代其所属自然人确认，但必须显式提供
    所属自然人的明确确认证据（owner_confirmed=true 且 owner_confirmation_note 非空），
    并记为 AGENT_PROXY，便于审计区分「代确认」与「本人点击」。
    """
    payload = payload or {}
    ensure_executor_present(iteration)
    if iteration["status"] != "IN_EXECUTION":
        raise ApiError("ITERATION_CLOSED", "迭代不在执行中，不能确认研发完成", 409,
                       {"status": iteration["status"]})
    owner_id = iteration["executor_owner_member_id"]
    if principal.is_agent:
        if principal.member_id != iteration["executor_member_id"]:
            raise ApiError("FORBIDDEN", "只有本迭代执行主理可以代为确认研发完成", 403)
        if principal.owner_member_id != owner_id:
            raise ApiError("FORBIDDEN", "Agent 只能代其所属自然人确认研发完成", 403)
        project = _project(conn, iteration["project_id"])
        if not project["allow_completion_confirm_proxy"]:
            raise ApiError(
                "PROJECT_PROXY_CONFIRM_DISABLED",
                "本项目未允许 Agent 代确认研发完成，需由所属自然人在界面确认",
                403,
                {"setting": "allow_completion_confirm_proxy"},
            )
        if payload.get("owner_confirmed") is not True:
            raise ApiError("OWNER_CONFIRMATION_REQUIRED",
                           "须所属自然人在会话中明确表示确认研发验收完成后，Agent 才能代为确认", 409)
        note = str(payload.get("owner_confirmation_note") or "").strip()
        if not note:
            raise ApiError("OWNER_CONFIRMATION_REQUIRED", "代确认须记录所属自然人的明确确认表述", 400)
        mode, agent_member_id, confirm_note = "AGENT_PROXY", principal.member_id, note
    else:
        if principal.member_id != owner_id:
            raise ApiError("FORBIDDEN", "只有执行主理的所属人可以确认研发完成", 403)
        mode, agent_member_id, confirm_note = "HUMAN", None, None
    now = utcnow()
    conn.execute(
        "UPDATE iterations SET completion_confirmed_by = ?, completion_confirmed_at = ?, "
        "completion_confirm_mode = ?, completion_confirm_agent_member_id = ?, "
        "completion_confirm_owner_member_id = ?, completion_confirm_note = ?, updated_at = ? WHERE id = ?",
        (principal.member_id, now, mode, agent_member_id, owner_id, confirm_note, now, iteration["id"]),
    )
    audit(conn, iteration["project_id"], principal.member_id, "iteration_completion_confirm", "iteration",
          iteration["iteration_no"], None,
          {"mode": mode, "confirmed_by": principal.member_id, "agent_member_id": agent_member_id,
           "owner_member_id": owner_id, "note": confirm_note, "confirmed_at": now})
    return get_iteration(conn, iteration["project_id"], iteration["iteration_no"])


def _release_note_text(groups: dict) -> str:
    sections = [("add", "新增"), ("fix", "修复"), ("adjust", "调整")]
    lines: list[str] = []
    for key, label in sections:
        values = [str(v).strip() for v in (groups.get(key) or []) if str(v).strip()]
        if values:
            lines.append(f"{label}")
            lines.extend(f"- {v}" for v in values)
            lines.append("")
    return "\n".join(lines).strip()


def _report_markdown(report: Any) -> str:
    if isinstance(report, str):
        return report
    if not isinstance(report, dict):
        return ""
    markdown = report.get("markdown")
    if isinstance(markdown, str):
        return markdown
    # 兼容早期以摘要对象提交的完成报告
    summary = str(report.get("summary") or "").strip()
    notes = str(report.get("notes") or "").strip()
    return "\n\n".join(part for part in (summary, notes) if part)


def report_missing_sections(markdown: str) -> list[dict]:
    headings = []
    for line in (markdown or "").splitlines():
        stripped = line.strip()
        if stripped.startswith("#"):
            headings.append(stripped.lstrip("#").strip())
    missing = []
    for code, name in REPORT_SECTIONS:
        aliases = REPORT_SECTION_ALIASES.get(code, (name,))
        if not any(any(alias in heading for alias in aliases) for heading in headings):
            missing.append({"code": code, "name": name})
    return missing


def _normalize_report(payload: dict) -> dict | None:
    if payload.get("report_markdown") is not None:
        raw = payload.get("report_markdown")
    else:
        raw = payload.get("completion_report")
    if raw is None:
        return None
    if isinstance(raw, str):
        markdown = raw
    elif isinstance(raw, dict):
        markdown = raw.get("markdown")
        if not isinstance(markdown, str):
            raise ApiError("INVALID_REPORT", "完成报告须包含 markdown 字段", 400)
    else:
        raise ApiError("INVALID_REPORT", "完成报告须为 Markdown 文本或包含 markdown 字段的对象", 400)
    if not markdown.strip():
        raise ApiError("INVALID_REPORT", "完成报告内容不能为空", 400)
    return {"markdown": markdown}


def _report_meta(markdown: str) -> dict:
    missing = report_missing_sections(markdown)
    return {
        "markdown": markdown,
        "chars": len(markdown),
        "missing_sections": [item["name"] for item in missing],
        "missing_codes": [item["code"] for item in missing],
    }


def report_payload(conn: sqlite3.Connection, iteration: sqlite3.Row) -> dict:
    from ..auth import member_summary

    original = load_json(iteration["completion_report"], None)
    original_markdown = _report_markdown(original) if original else ""
    rows = conn.execute(
        "SELECT * FROM iteration_report_revisions WHERE iteration_id = ? ORDER BY revision_no ASC",
        (iteration["id"],),
    ).fetchall()
    latest = rows[-1]["markdown"] if rows else original_markdown
    missing = report_missing_sections(latest) if (original or rows) else [
        {"code": code, "name": name} for code, name in REPORT_SECTIONS
    ]
    submitted_by_id = original.get("submitted_by") if isinstance(original, dict) else None
    return {
        "iteration_no": iteration["iteration_no"],
        "has_report": bool(original or rows),
        "markdown": latest,
        "original_markdown": original_markdown,
        "chars": len(latest),
        "submitted_by": member_summary(conn, submitted_by_id),
        "submitted_at": original.get("submitted_at") if isinstance(original, dict) else None,
        "missing_sections": [item["name"] for item in missing],
        "missing_section_codes": [item["code"] for item in missing],
        "revisions": [
            {
                "revision_no": row["revision_no"],
                "editor": member_summary(conn, row["editor_member_id"]),
                "diff_note": row["diff_note"],
                "chars": len(row["markdown"]),
                "created_at": row["created_at"],
            }
            for row in rows
        ],
    }


def append_report_revision(conn: sqlite3.Connection, principal, iteration: sqlite3.Row, payload: dict) -> dict:
    ensure_executor_present(iteration)
    if not iteration["completion_report"]:
        raise ApiError("REPORT_NOT_FOUND", "该迭代还没有完成报告", 404)
    if iteration["status"] not in ("DEV_DONE", "RELEASED"):
        raise ApiError("REPORT_NOT_EDITABLE", "研发完成后才能追加修订", 409, {"status": iteration["status"]})
    allowed = principal.is_admin or principal.member_id in (
        iteration["executor_member_id"], iteration["executor_owner_member_id"],
    )
    if not allowed:
        raise ApiError("FORBIDDEN", "只有项目管理员、执行主理或执行主理所属人可以追加修订", 403)
    markdown = str(payload.get("markdown") or "").strip()
    if not markdown:
        raise ApiError("REVISION_MARKDOWN_REQUIRED", "修订内容不能为空", 400)
    diff_note = str(payload.get("diff_note") or "").strip()
    if not diff_note:
        raise ApiError("REVISION_NOTE_REQUIRED", "须写明本次修订的差异说明", 400)
    last = conn.execute(
        "SELECT MAX(revision_no) AS n FROM iteration_report_revisions WHERE iteration_id = ?",
        (iteration["id"],),
    ).fetchone()["n"] or 0
    now = utcnow()
    conn.execute(
        "INSERT INTO iteration_report_revisions (iteration_id, revision_no, markdown, editor_member_id, "
        "diff_note, created_at) VALUES (?, ?, ?, ?, ?, ?)",
        (iteration["id"], last + 1, markdown, principal.member_id, diff_note, now),
    )
    # 原文保持不变，只刷新缺节提示等元数据
    stored = load_json(iteration["completion_report"], {}) or {}
    meta = _report_meta(markdown)
    meta.pop("markdown", None)
    stored.update(meta)
    conn.execute(
        "UPDATE iterations SET completion_report = ?, updated_at = ? WHERE id = ?",
        (dump_json(stored), now, iteration["id"]),
    )
    audit(conn, iteration["project_id"], principal.member_id, "iteration_report_revise", "iteration",
          iteration["iteration_no"], None, {"revision_no": last + 1, "diff_note": diff_note})
    return report_payload(conn, get_iteration(conn, iteration["project_id"], iteration["iteration_no"]))


def complete_iteration(conn: sqlite3.Connection, principal, iteration: sqlite3.Row, payload: dict) -> sqlite3.Row:
    ensure_executor_present(iteration)
    if iteration["status"] != "IN_EXECUTION":
        raise ApiError("ITERATION_CLOSED", "只有执行中的迭代可以上报研发完成", 409,
                       {"status": iteration["status"]})
    if principal.member_id != iteration["executor_member_id"]:
        raise ApiError("NOT_ITERATION_OWNER", "只有本迭代执行主理可以上报研发完成", 403)
    if not iteration["completion_confirmed_by"]:
        raise ApiError("OWNER_NOT_CONFIRMED", "缺少所属人的研发完成确认", 409)
    report = _normalize_report(payload)
    if report is None:
        raise ApiError("INVALID_REPORT", "须提交完成报告", 400)
    note = payload.get("release_note") or {}
    if isinstance(note, str):
        note = {"text": note}
    if not isinstance(note, dict):
        raise ApiError("INVALID_RELEASE_NOTE", "更新说明须为分组对象或文本", 400)
    note.setdefault("add", [])
    note.setdefault("fix", [])
    note.setdefault("adjust", [])
    note["text"] = note.get("text") or _release_note_text(note)
    now = utcnow()
    reported = {**_report_meta(report["markdown"]), "submitted_by": principal.member_id, "submitted_at": now}
    conn.execute(
        "UPDATE iterations SET status = 'DEV_DONE', stage = 'READY_RELEASE', ended_at = ?, completion_report = ?, "
        "release_note = ?, release_note_generated_by = ?, release_note_generated_at = ?, updated_at = ? WHERE id = ?",
        (now, dump_json(reported), dump_json(note), principal.member_id, now, now, iteration["id"]),
    )
    conn.execute(
        "UPDATE work_items SET status = 'DONE', updated_at = ? WHERE iteration_id = ? AND status = 'SCHEDULED'",
        (now, iteration["id"]),
    )
    confirm_mode = iteration["completion_confirm_mode"] or "HUMAN"
    audit(conn, iteration["project_id"], principal.member_id, "iteration_complete", "iteration",
          iteration["iteration_no"], {"status": "IN_EXECUTION"},
          {"status": "DEV_DONE", "confirmed_by": iteration["completion_confirmed_by"],
           "confirm_mode": confirm_mode,
           "confirm_agent_member_id": iteration["completion_confirm_agent_member_id"],
           "confirm_owner_member_id": iteration["completion_confirm_owner_member_id"]})
    notify_project(conn, iteration["project_id"], "iteration_status",
                   f"迭代 {iteration['iteration_no']} 已研发完成，等待发布",
                   "iteration", iteration["iteration_no"])
    notify_admins(conn, iteration["project_id"], "iteration_waiting_release",
                  f"迭代 {iteration['iteration_no']} 已研发完成，等待发布",
                  "iteration", iteration["iteration_no"])
    return get_iteration(conn, iteration["project_id"], iteration["iteration_no"])


def release_iteration(conn: sqlite3.Connection, principal, iteration: sqlite3.Row) -> sqlite3.Row:
    ensure_executor_present(iteration)
    if iteration["status"] != "DEV_DONE":
        raise ApiError("INVALID_ITERATION_STATUS", "只有研发完成的迭代可以发布", 409,
                       {"status": iteration["status"]})
    now = utcnow()
    conn.execute(
        "UPDATE iterations SET status = 'RELEASED', released_by = ?, released_at = ?, "
        "release_note_adopted = 1, updated_at = ? WHERE id = ?",
        (principal.member_id, now, now, iteration["id"]),
    )
    audit(conn, iteration["project_id"], principal.member_id, "iteration_release", "iteration",
          iteration["iteration_no"], {"status": "DEV_DONE"}, {"status": "RELEASED", "released_at": now})
    notify_project(conn, iteration["project_id"], "iteration_status",
                   f"迭代 {iteration['iteration_no']} 已发布，迭代闭环",
                   "iteration", iteration["iteration_no"])
    memory_service.refresh_overview(conn, iteration["project_id"])
    return get_iteration(conn, iteration["project_id"], iteration["iteration_no"])


def abort_iteration(conn: sqlite3.Connection, principal, iteration: sqlite3.Row, reason: str) -> sqlite3.Row:
    ensure_executor_present(iteration)
    if iteration["status"] in ("RELEASED", "ABORTED"):
        raise ApiError("ITERATION_CLOSED", "迭代已发布或已中止，不能再中止", 409, {"status": iteration["status"]})
    reason = (reason or "").strip()
    if not reason:
        raise ApiError("ABORT_REASON_REQUIRED", "中止须写明原因", 400)
    now = utcnow()
    conn.execute(
        "UPDATE iterations SET status = 'ABORTED', abort_reason = ?, aborted_by = ?, aborted_at = ?, "
        "ended_at = ?, updated_at = ? WHERE id = ?",
        (reason, principal.member_id, now, now, now, iteration["id"]),
    )
    conn.execute(
        "UPDATE work_items SET status = 'PENDING', iteration_id = NULL, updated_at = ? "
        "WHERE iteration_id = ? AND status IN ('PENDING', 'SCHEDULED')",
        (now, iteration["id"]),
    )
    audit(conn, iteration["project_id"], principal.member_id, "iteration_abort", "iteration",
          iteration["iteration_no"], {"status": iteration["status"]},
          {"status": "ABORTED", "reason": reason})
    notify_project(conn, iteration["project_id"], "iteration_status",
                   f"迭代 {iteration['iteration_no']} 已中止：{reason}",
                   "iteration", iteration["iteration_no"])
    return get_iteration(conn, iteration["project_id"], iteration["iteration_no"])


def missing_executor_iterations(conn: sqlite3.Connection) -> list[dict]:
    """全系统「执行主理已缺失」的迭代，供超管指派新主理或中止。"""
    rows = conn.execute(
        "SELECT i.iteration_no, i.status, i.stage, i.executor_member_id, i.executor_missing_at, "
        "i.executor_missing_reason, p.project_key, p.name AS project_name, "
        "CASE WHEN m.deleted_at IS NOT NULL THEN m.name || '（已删除）' ELSE m.name END AS executor_name "
        "FROM iterations i JOIN projects p ON p.id = i.project_id "
        "LEFT JOIN members m ON m.id = i.executor_member_id "
        "WHERE i.executor_missing_at IS NOT NULL ORDER BY i.id DESC"
    ).fetchall()
    return [
        {
            "iteration_no": r["iteration_no"],
            "project_key": r["project_key"],
            "project_name": r["project_name"],
            "status": r["status"],
            "stage": r["stage"],
            "executor_member_id": r["executor_member_id"],
            "executor_name": r["executor_name"],
            "missing_at": r["executor_missing_at"],
            "missing_reason": r["executor_missing_reason"],
        }
        for r in rows
    ]


def executor_candidates(conn: sqlite3.Connection, project_id: int) -> list[dict]:
    """本项目内可接任执行主理的 Agent：启用且具备执行成员角色。"""
    rows = conn.execute(
        "SELECT m.*, o.name AS owner_name FROM members m LEFT JOIN members o ON o.id = m.owner_member_id "
        "WHERE m.project_id = ? AND m.kind = 'agent' AND m.active = 1 AND m.removed_at IS NULL "
        "ORDER BY m.id",
        (project_id,),
    ).fetchall()
    return [
        {
            "member_id": int(r["id"]),
            "name": r["name"],
            "client_id": r["client_id"],
            "owner_name": r["owner_name"],
        }
        for r in rows if ROLE_EXECUTOR in load_json(r["roles"], [])
    ]


def reassign_missing_executor(conn: sqlite3.Connection, actor_account_id: int, iteration: sqlite3.Row,
                              member_id: int) -> sqlite3.Row:
    if not iteration["executor_missing_at"]:
        raise ApiError("EXECUTOR_NOT_MISSING", "该迭代的执行主理未缺失，无需指派", 409,
                       {"iteration_no": iteration["iteration_no"]})
    agent = conn.execute(
        "SELECT * FROM members WHERE id = ? AND project_id = ? AND kind = 'agent'",
        (member_id, iteration["project_id"]),
    ).fetchone()
    if not agent or not agent["active"] or agent["removed_at"]:
        raise ApiError("INVALID_EXECUTOR", "只能指派本项目内启用的 Agent", 400, {"member_id": member_id})
    if ROLE_EXECUTOR not in load_json(agent["roles"], []):
        raise ApiError("INVALID_EXECUTOR", "该 Agent 不具备执行权限，不能担任执行主理", 400,
                       {"member_id": member_id})
    now = utcnow()
    before = {"executor_member_id": iteration["executor_member_id"],
              "executor_name": (conn.execute("SELECT name FROM members WHERE id = ?",
                                             (iteration["executor_member_id"],)).fetchone() or {"name": None})["name"]}
    conn.execute(
        "UPDATE iterations SET executor_member_id = ?, executor_owner_member_id = ?, "
        "executor_missing_at = NULL, executor_missing_reason = NULL, updated_at = ? WHERE id = ?",
        (member_id, agent["owner_member_id"], now, iteration["id"]),
    )
    audit(conn, iteration["project_id"], None, "iteration_executor_reassign", "iteration",
          iteration["iteration_no"], before,
          {"executor_member_id": member_id, "executor_name": agent["name"],
           "by_system_account_id": actor_account_id}, actor_account_id=actor_account_id)
    system_audit(conn, actor_account_id, "iteration_executor_reassign", "iteration", iteration["iteration_no"],
                 before, {"project_key": conn.execute("SELECT project_key FROM projects WHERE id = ?",
                                                      (iteration["project_id"],)).fetchone()["project_key"],
                          "executor_member_id": member_id, "executor_name": agent["name"]})
    notify_project(conn, iteration["project_id"], "iteration_status",
                   f"迭代 {iteration['iteration_no']} 已指派新的执行主理：{agent['name']}",
                   "iteration", iteration["iteration_no"])
    return get_iteration(conn, iteration["project_id"], iteration["iteration_no"])


def system_abort_iteration(conn: sqlite3.Connection, actor_account_id: int, iteration: sqlite3.Row,
                           reason: str) -> sqlite3.Row:
    """超管中止执行主理缺失的迭代：状态改为已中止并释放占用名额。"""
    if not iteration["executor_missing_at"]:
        raise ApiError("EXECUTOR_NOT_MISSING", "该迭代的执行主理未缺失，无需按缺失场景中止", 409,
                       {"iteration_no": iteration["iteration_no"]})
    if iteration["status"] in ("RELEASED", "ABORTED"):
        raise ApiError("ITERATION_CLOSED", "迭代已发布或已中止，不能再中止", 409, {"status": iteration["status"]})
    reason = (reason or "").strip()
    if not reason:
        raise ApiError("ABORT_REASON_REQUIRED", "中止须写明原因", 400)
    now = utcnow()
    conn.execute(
        "UPDATE iterations SET status = 'ABORTED', abort_reason = ?, aborted_by = NULL, aborted_at = ?, "
        "ended_at = ?, executor_missing_at = NULL, executor_missing_reason = NULL, updated_at = ? WHERE id = ?",
        (reason, now, now, now, iteration["id"]),
    )
    conn.execute(
        "UPDATE work_items SET status = 'PENDING', iteration_id = NULL, updated_at = ? "
        "WHERE iteration_id = ? AND status IN ('PENDING', 'SCHEDULED')",
        (now, iteration["id"]),
    )
    audit(conn, iteration["project_id"], None, "iteration_abort", "iteration", iteration["iteration_no"],
          {"status": iteration["status"], "executor_missing": True},
          {"status": "ABORTED", "reason": reason, "by": "super_admin",
           "by_system_account_id": actor_account_id}, actor_account_id=actor_account_id)
    system_audit(conn, actor_account_id, "iteration_abort", "iteration", iteration["iteration_no"],
                 {"status": iteration["status"], "executor_missing": True},
                 {"status": "ABORTED", "reason": reason})
    notify_project(conn, iteration["project_id"], "iteration_status",
                   f"迭代 {iteration['iteration_no']} 已由超管中止：{reason}",
                   "iteration", iteration["iteration_no"])
    return get_iteration(conn, iteration["project_id"], iteration["iteration_no"])


def add_iteration_item(conn: sqlite3.Connection, principal, iteration: sqlite3.Row, payload: dict) -> sqlite3.Row:
    ensure_executor_present(iteration)
    if iteration["status"] != "IN_EXECUTION":
        raise ApiError("ITERATION_CLOSED", "只有执行中的迭代可以登记计划外条目", 409, {"status": iteration["status"]})
    if payload.get("agent_only") and principal.member_id != iteration["executor_member_id"]:
        raise ApiError("NOT_ITERATION_OWNER", "只有本迭代执行主理可以登记条目", 403)
    project = _project(conn, iteration["project_id"])
    source = "ITERATION_AGENT" if principal.is_agent else "ITERATION_MEMBER"
    owner_id = principal.owner_member_id if principal.is_agent else None
    from .pools import create_work_item
    item = create_work_item(
        conn, project, principal, payload, source=source, status="SCHEDULED",
        iteration_id=iteration["id"], owner_member_id=owner_id,
    )
    now = utcnow()
    conn.execute(
        "INSERT INTO iteration_items(iteration_id, item_no, reason_code, position, is_extra, added_at) "
        "VALUES(?,?,?,?,?,?)",
        (iteration["id"], item["item_no"], None, 1000 + _extras_count(conn, iteration["id"]), 1, now),
    )
    audit(conn, iteration["project_id"], principal.member_id, "iteration_item_add", "work_item",
          item["item_no"], None, {"iteration_no": iteration["iteration_no"], "source": source})
    notify_executor(conn, iteration, "iteration_item_added",
                    f"迭代 {iteration['iteration_no']} 新增条目 {item['item_no']}：{item['title']}")
    return get_work_item(conn, iteration["project_id"], item["item_no"])


def remove_iteration_item(conn: sqlite3.Connection, principal, iteration: sqlite3.Row, item_no: str) -> sqlite3.Row:
    ensure_executor_present(iteration)
    item = get_work_item(conn, iteration["project_id"], item_no)
    link = conn.execute(
        "SELECT * FROM iteration_items WHERE iteration_id = ? AND item_no = ?",
        (iteration["id"], item_no),
    ).fetchone()
    if item["iteration_id"] != iteration["id"] or not link:
        raise ApiError("ITEM_NOT_IN_ITERATION", "该条目不属于此迭代", 404)
    if iteration["status"] in ("DEV_DONE", "RELEASED", "ABORTED"):
        raise ApiError("ITERATION_CLOSED", "迭代已收口，条目不可移出", 409, {"status": iteration["status"]})
    if not link["is_extra"]:
        raise ApiError("ITEM_NOT_EXTRA", "只能移出迭代内手动新增的条目", 409, {"item_no": item_no})
    if principal.member_id not in (iteration["executor_member_id"], iteration["executor_owner_member_id"]):
        raise ApiError("FORBIDDEN", "只有执行主理或其所属人可以移出条目", 403)
    conn.execute("DELETE FROM iteration_items WHERE iteration_id = ? AND item_no = ?", (iteration["id"], item_no))
    conn.execute(
        "UPDATE work_items SET status = 'PENDING', iteration_id = NULL, updated_at = ? WHERE id = ?",
        (utcnow(), item["id"]),
    )
    audit(conn, iteration["project_id"], principal.member_id, "iteration_item_remove", "work_item",
          item_no, {"iteration_no": iteration["iteration_no"], "status": item["status"]},
          {"status": "PENDING"})
    return get_work_item(conn, iteration["project_id"], item_no)
