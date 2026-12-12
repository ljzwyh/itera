"""迭代全流程：创建、评审、接取、进展、完成确认、发布、中止。"""

from __future__ import annotations

import sqlite3
from typing import Any

from ..common import ApiError, dump_json, load_json, parse_time, utcnow
from ..constants import (
    IMPL_DIFF_LABELS,
    ITERATION_STATUS_LABELS,
    REASON_LABELS,
    RELEASE_VERSION_MAX_CHARS,
    REJECT_TYPES,
    REPORT_SECTION_ALIASES,
    REPORT_SECTIONS,
    ROLE_ADMIN,
    ROLE_EXECUTOR,
    ROLE_REQUIREMENT_ADMIN,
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
    audit_create,
    effective_member_roles,
    get_iteration,
    get_work_item,
    notify,
    notify_admins,
    notify_executor,
    notify_project,
    open_iteration,
    requirement_admin_ids,
    submit_identity,
)


def _project(conn: sqlite3.Connection, project_id: int) -> sqlite3.Row:
    return conn.execute("SELECT * FROM projects WHERE id = ?", (project_id,)).fetchone()


def ensure_executor_present(iteration: sqlite3.Row) -> None:
    """执行主理是否可用只做提醒，不再作为状态或写命令的拦截条件（见 iteration_availability）。"""
    return None


def assert_execution_permission(conn: sqlite3.Connection, iteration: sqlite3.Row, principal) -> None:
    """写操作前提：责任主理与实际执行者都必须持有执行角色，且操作者须为其中之一或项目负责人。

    该判断先于状态拦截执行，避免取消状态拦截后出现无权限却可写的空档。
    """
    for key in ("responsible_member_id", "executor_member_id"):
        member_id = iteration[key]
        if member_id and ROLE_EXECUTOR not in effective_member_roles(conn, member_id):
            raise ApiError(
                "EXECUTOR_ROLE_REQUIRED",
                "责任主理或实际执行者已失去执行角色，不能对该迭代执行写操作",
                403,
                {"iteration_no": iteration["iteration_no"], "member_id": member_id},
            )
    if principal.is_admin:
        return
    allowed = {iteration["responsible_member_id"], iteration["executor_member_id"],
               iteration["executor_owner_member_id"]}
    if principal.member_id not in allowed:
        raise ApiError("NOT_ITERATION_OWNER", "只有责任主理或实际执行者可以写入该迭代", 403)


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


# 需求原文中会影响实现方案的字段：用于比对「源头修改」与「执行结果差异」。
SOURCE_SNAPSHOT_FIELDS = (
    "type", "title", "description", "domain", "impact", "severity",
    "importance", "urgency", "acceptance", "prereq_note",
)


def _source_snapshot(item: sqlite3.Row) -> dict:
    data: dict[str, Any] = {}
    for field in SOURCE_SNAPSHOT_FIELDS:
        value = item[field]
        if field in ("importance", "urgency"):
            value = 1 if value else 0
        data[field] = value
    return data


def source_changed_fields(link: sqlite3.Row, item: sqlite3.Row) -> tuple[bool, list[str]]:
    """对比加入迭代时的原文快照与当前原文；存量条目首次比对时以当前内容补快照，避免误报。"""
    baseline = load_json(link["baseline"], None)
    current = _source_snapshot(item)
    if not isinstance(baseline, dict):
        return False, []
    changed = [field for field in SOURCE_SNAPSHOT_FIELDS if baseline.get(field) != current.get(field)]
    return bool(changed), changed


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
                reason_code: str | None = None, extra: bool = False, start_position: int = 0,
                identity: dict | None = None, schedule: bool = False) -> None:
    now = utcnow()
    identity = identity or {"channel": None, "subject_type": None, "subject_owner_member_id": None}
    for position, item in enumerate(items, start=start_position):
        conn.execute(
            "INSERT INTO iteration_items(iteration_id, item_no, reason_code, position, is_extra, baseline, "
            "submit_channel, subject_type, subject_owner_member_id, added_at) VALUES(?,?,?,?,?,?,?,?,?,?)",
            (iteration_id, item["item_no"], reason_code, position, 1 if extra else 0,
             dump_json(_source_snapshot(item)),
             identity["channel"], identity["subject_type"], identity["subject_owner_member_id"], now),
        )
        if schedule:
            conn.execute(
                "UPDATE work_items SET iteration_id = ?, status = 'SCHEDULED', updated_at = ? WHERE id = ?",
                (iteration_id, now, item["id"]),
            )
        else:
            conn.execute(
                "UPDATE work_items SET iteration_id = ?, updated_at = ? WHERE id = ?",
                (iteration_id, now, item["id"]),
            )


def _iteration_item_context(conn: sqlite3.Connection, iteration: sqlite3.Row) -> list[dict]:
    links = conn.execute(
        "SELECT * FROM iteration_items WHERE iteration_id = ? ORDER BY position ASC, id ASC",
        (iteration["id"],),
    ).fetchall()
    context: list[dict] = []
    for link in links:
        item = conn.execute(
            "SELECT * FROM work_items WHERE project_id = ? AND item_no = ?",
            (iteration["project_id"], link["item_no"]),
        ).fetchone()
        if item:
            context.append({"link": link, "item": item})
    return context


def _diff_items(conn: sqlite3.Connection, iteration: sqlite3.Row) -> list[dict]:
    items: list[dict] = []
    for entry in _iteration_item_context(conn, iteration):
        link, item = entry["link"], entry["item"]
        diff = link["impl_diff"]
        source_changed, source_fields = source_changed_fields(link, item)
        items.append({
            "item_no": item["item_no"],
            "title": item["title"],
            "type": item["type"],
            "is_extra": bool(link["is_extra"]),
            "added_at": link["added_at"],
            "diff": diff,
            "diff_label": IMPL_DIFF_LABELS.get(diff, "未填写") if diff else "未填写",
            "note": link["impl_diff_note"] or "",
            "source_changed": source_changed,
            "source_change_fields": source_fields,
        })
    return items


def _diff_summary(items: list[dict]) -> dict:
    return {
        "total": len(items),
        "consistent": sum(1 for i in items if i["diff"] == "CONSISTENT"),
        "difference": sum(1 for i in items if i["diff"] == "DIFF"),
        "pending": sum(1 for i in items if not i["diff"]),
        "source_changed": sum(1 for i in items if i["source_changed"]),
    }


def _normalize_items_diff(items: list[dict], payload: dict) -> dict[str, dict]:
    raw = payload.get("items_diff")
    if not isinstance(raw, list):
        raise ApiError("ITEM_DIFF_REQUIRED", "提交完成报告前须逐条选择实现差异：一致或差异", 400,
                       {"missing": [i["item_no"] for i in items]})
    by_no = {i["item_no"]: i for i in items}
    provided: dict[str, dict] = {}
    unknown: list[str] = []
    invalid: list[str] = []
    missing_notes: list[str] = []
    for entry in raw:
        if not isinstance(entry, dict):
            raise ApiError("INVALID_ITEMS_DIFF", "items_diff 须为对象数组", 400)
        item_no = str(entry.get("item_no") or "").strip()
        if item_no not in by_no:
            unknown.append(item_no or "(空编号)")
            continue
        raw_diff = str(entry.get("diff") or entry.get("implementation_diff") or "").strip()
        if raw_diff in ("一致", "CONSISTENT", "same"):
            diff = "CONSISTENT"
        elif raw_diff in ("差异", "DIFF", "different"):
            diff = "DIFF"
        else:
            invalid.append(item_no)
            continue
        note = str(entry.get("note") or entry.get("diff_note") or "").strip()
        if diff == "DIFF" and not note:
            missing_notes.append(item_no)
        provided[item_no] = {"diff": diff, "note": note}
    missing = [no for no in by_no if no not in provided]
    if unknown:
        raise ApiError("ITEM_DIFF_UNKNOWN_ITEM", "实现差异包含不属于本迭代的条目", 409,
                       {"unknown": unknown})
    if invalid:
        raise ApiError("INVALID_ITEMS_DIFF", "实现差异只能选择「一致」或「差异」", 400,
                       {"invalid": invalid})
    if missing:
        raise ApiError("ITEM_DIFF_REQUIRED", "提交完成报告前须逐条选择实现差异：一致或差异", 400,
                       {"missing": missing})
    if missing_notes:
        raise ApiError("ITEM_DIFF_NOTE_REQUIRED", "选择「差异」时必须填写差异说明", 400,
                       {"missing": missing_notes})
    return provided


def _apply_items_diff(conn: sqlite3.Connection, iteration: sqlite3.Row, principal,
                      payload: dict) -> tuple[list[dict], dict]:
    """把逐条实现差异写入迭代条目，并同步记录需求原文是否被源头修改。"""
    items = _diff_items(conn, iteration)
    provided = _normalize_items_diff(items, payload)
    now = utcnow()
    records: list[dict] = []
    for entry in _iteration_item_context(conn, iteration):
        link, item = entry["link"], entry["item"]
        current = _source_snapshot(item)
        baseline = load_json(link["baseline"], None)
        if not isinstance(baseline, dict):
            baseline = current
        changed = [field for field in SOURCE_SNAPSHOT_FIELDS if baseline.get(field) != current.get(field)]
        diff = provided[item["item_no"]]
        conn.execute(
            "UPDATE iteration_items SET baseline = ?, source_changed = ?, source_change_fields = ?, "
            "impl_diff = ?, impl_diff_note = ?, impl_diff_at = ?, impl_diff_by_member_id = ? WHERE id = ?",
            (dump_json(baseline), 1 if changed else 0, dump_json(changed), diff["diff"],
             diff["note"] or None, now, principal.member_id, link["id"]),
        )
        records.append({
            "item_no": item["item_no"], "title": item["title"], "type": item["type"],
            "is_extra": bool(link["is_extra"]), "added_at": link["added_at"],
            "diff": diff["diff"], "diff_label": IMPL_DIFF_LABELS[diff["diff"]],
            "note": diff["note"], "source_changed": bool(changed),
            "source_change_fields": changed,
        })
    return records, _diff_summary(records)


def report_state(conn: sqlite3.Connection, iteration: sqlite3.Row) -> dict:
    """完成报告与当前条目的对照状态：缺差异、条目变化或原文源头修改都视为需重新提交。

    报告提交后移出条目：人工（网页）移出只做软提示，不把报告判为过期；Agent 通道（C18）
    移出会把 report_needs_resubmit 置 1，强制在确认/发布前重新提交完成报告。
    """
    items = _diff_items(conn, iteration)
    summary = _diff_summary(items)
    missing = [i["item_no"] for i in items if not i["diff"]]
    stored = load_json(iteration["completion_report"], None)
    stored = stored if isinstance(stored, dict) else {}
    stored_items = stored.get("items_diff")
    try:
        removal_log = load_json(iteration["report_removal_log"], []) or []
    except (IndexError, KeyError):
        removal_log = []
    if not isinstance(removal_log, list):
        removal_log = []
    try:
        resubmit_required = bool(iteration["report_needs_resubmit"])
    except (IndexError, KeyError):
        resubmit_required = False
    human_removed = {e.get("item_no") for e in removal_log
                     if isinstance(e, dict) and e.get("source") == "HUMAN"}
    stale = False
    reasons: list[str] = []
    if isinstance(stored_items, list) and stored_items:
        stored_map = {str(r.get("item_no")): r for r in stored_items if isinstance(r, dict)}
        current_map = {i["item_no"]: i for i in items}
        # 人工移出的条目不算范围不一致：只在界面软提示，不阻断确认。
        effective_stored = {k: v for k, v in stored_map.items() if k not in human_removed}
        if set(effective_stored) != set(current_map):
            stale = True
            reasons.append("条目范围已变化")
        else:
            for item_no, item in current_map.items():
                saved = effective_stored[item_no]
                if saved.get("diff") != item["diff"]:
                    stale = True
                    reasons.append("实现差异选择已变化")
                    break
            now_sources = {no: i["source_change_fields"] for no, i in current_map.items()}
            saved_sources = {
                no: list(saved.get("source_change_fields") or [])
                for no, saved in effective_stored.items()
            }
            if now_sources != saved_sources and "条目范围已变化" not in reasons:
                stale = True
                reasons.append("条目内容在报告提交后发生源头修改")
        submitted = parse_time(stored.get("submitted_at"))
        latest_added = max((parse_time(i["added_at"]) for i in items if i["added_at"]), default=None)
        if submitted and latest_added and latest_added > submitted and "条目范围已变化" not in reasons:
            stale = True
            reasons.append("报告提交后有新增条目")
    elif stored.get("submitted_at"):
        stale = True
        reasons.append("报告尚未逐条登记实现差异")
    if resubmit_required:
        stale = True
        reasons.append("移出条目后需重新提交完成报告")
    return {
        "items": items,
        "summary": summary,
        "missing": missing,
        "stale": stale,
        "stale_reason": "；".join(dict.fromkeys(reasons)),
        "scope_removals": [e for e in removal_log if isinstance(e, dict)],
        "scope_removal_after_report": bool(removal_log),
        "resubmit_required": resubmit_required,
    }


def _new_iteration(conn: sqlite3.Connection, project: sqlite3.Row, principal, creation_path: str,
                   goal_period: str | None, draft_notes: list[dict],
                   identity: dict | None = None) -> sqlite3.Row:
    seq = next_seq(conn, "iterations", project["id"])
    iteration_no = f"IT-{project['project_key']}-{seq:04d}"
    strategy = conn.execute(
        "SELECT COALESCE(MAX(version), 1) AS v FROM strategy_versions WHERE project_id = ?",
        (project["id"],),
    ).fetchone()
    strategy_version = int(strategy["v"])
    identity = identity or submit_identity(principal, "MCP" if principal.is_agent else "NATURAL_API")
    now = utcnow()
    conn.execute(
        "INSERT INTO iterations(project_id, iteration_no, seq, revision, status, creation_path, strategy_version, "
        "goal_period, draft_notes, submit_channel, subject_type, subject_owner_member_id, created_by, created_at, "
        "updated_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (project["id"], iteration_no, seq, 1, "DRAFT", creation_path, strategy_version, goal_period,
         dump_json(draft_notes), identity["channel"], identity["subject_type"],
         identity["subject_owner_member_id"], principal.member_id, now, now),
    )
    return get_iteration(conn, project["id"], iteration_no)


def create_manual_iteration(conn: sqlite3.Connection, principal, project: sqlite3.Row, payload: dict,
                            identity: dict | None = None) -> sqlite3.Row:
    item_nos = payload.get("item_nos") or []
    if not isinstance(item_nos, list) or not item_nos:
        raise ApiError("NO_ITEMS", "人工创建迭代至少需要选择 1 条条目", 400)
    items = _validate_available(conn, project["id"], [str(n) for n in item_nos])
    identity = identity or submit_identity(principal, "NATURAL_API")
    iteration = _new_iteration(conn, project, principal, "MANUAL", payload.get("goal_period"), [],
                               identity=identity)
    _link_items(conn, iteration["id"], items, identity=identity)
    audit_create(conn, project["id"], principal.member_id, "iteration_create", "iteration",
                 iteration["iteration_no"], identity, extra={
                     "path": "MANUAL", "items": [i["item_no"] for i in items]})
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

    identity = submit_identity(principal, "MCP")
    iteration = _new_iteration(conn, project, principal, "AGENT_DRAFT", payload.get("goal_period"), notes,
                               identity=identity)
    _link_items(conn, iteration["id"], selected, reason_code="SELECTED", identity=identity)
    audit_create(conn, project["id"], principal.member_id, "iteration_create", "iteration",
                 iteration["iteration_no"], identity, extra={
                     "path": "AGENT_DRAFT", "items": [i["item_no"] for i in selected]})
    return get_iteration(conn, project["id"], iteration["iteration_no"]), []


def add_items_to_iteration(conn: sqlite3.Connection, principal, iteration: sqlite3.Row,
                           item_nos: list[str]) -> sqlite3.Row:
    """把池内待处理条目追加到迭代末尾。

    草案与待评审阶段属于计划内范围调整；执行中确认完成前也允许加入，记为「临时加入」，
    加入后完成报告会变为过期状态，需要重新提交报告草稿。
    """
    status = iteration["status"]
    if status not in ("DRAFT", "PENDING_REVIEW", "IN_EXECUTION"):
        raise ApiError("ITERATION_CLOSED", "仅草案、待评审或执行中（确认完成前）的迭代可以追加池内条目", 409,
                       {"status": status})
    if status == "IN_EXECUTION":
        if iteration["completion_confirmed_by"]:
            raise ApiError("ITERATION_CLOSED", "迭代已确认研发完成，不能再追加条目", 409, {"status": status})
        assert_execution_permission(conn, iteration, principal)
        if not principal.is_admin and principal.member_id not in (
            iteration["executor_member_id"], iteration["executor_owner_member_id"],
        ):
            raise ApiError("NOT_ITERATION_OWNER", "只有执行主理或责任主理可以给执行中的迭代追加条目", 403)
    elif not (principal.member_id == iteration["created_by"] or principal.is_admin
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
    reason_code = {"DRAFT": "DRAFT_ADDED", "PENDING_REVIEW": "SCOPE_ADJUSTED",
                   "IN_EXECUTION": "PLAN_OUT"}[status]
    extra = status == "IN_EXECUTION"
    identity = submit_identity(principal, "MCP" if principal.is_agent else "NATURAL_API")
    _link_items(conn, iteration["id"], items, reason_code=reason_code, extra=extra,
                start_position=int(start), identity=identity, schedule=extra)
    scope_changed = status == "PENDING_REVIEW"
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
           "scope_changed": scope_changed, "report_outdated": extra})
    if extra:
        notify_executor(conn, iteration, "iteration_item_added",
                        f"迭代 {iteration['iteration_no']} 临时加入 {len(items)} 条条目，请重新提交完成报告")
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
    # 已有责任主理但尚未接取时，只有该主理（或其名下 Agent）可以接取；项目负责人可先更换主理。
    designated = iteration["responsible_member_id"]
    if designated and owner_id != designated and not principal.is_admin:
        raise ApiError("RESPONSIBLE_ASSIGNED", "该迭代已指定责任主理，只有其本人或其名下 Agent 可以接取",
                       403, {"iteration_no": iteration["iteration_no"], "responsible_member_id": designated})
    now = utcnow()
    suggested = principal.member_id if principal.is_agent else None
    conn.execute(
        "UPDATE iterations SET status = 'IN_EXECUTION', executor_member_id = ?, executor_owner_member_id = ?, "
        "responsible_member_id = ?, suggested_agent_member_id = ?, started_at = ?, stage = 'IN_DEV', "
        "updated_at = ? WHERE id = ?",
        (principal.member_id, owner_id, designated or owner_id, suggested, now, now, iteration["id"]),
    )
    audit(conn, iteration["project_id"], principal.member_id, "iteration_take", "iteration",
          iteration["iteration_no"], {"status": "APPROVED"},
          {"status": "IN_EXECUTION", "executor_member_id": principal.member_id,
           "responsible_member_id": designated or owner_id, "suggested_agent_member_id": suggested,
           "started_at": now})
    notify_project(conn, iteration["project_id"], "iteration_status",
                   f"迭代 {iteration['iteration_no']} 已进入执行中，执行主理：{principal.display_name}",
                   "iteration", iteration["iteration_no"])
    refreshed = get_iteration(conn, iteration["project_id"], iteration["iteration_no"])
    return task_pack(conn, refreshed)


def switch_stage(conn: sqlite3.Connection, principal, iteration: sqlite3.Row, stage: str) -> sqlite3.Row:
    assert_execution_permission(conn, iteration, principal)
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
    assert_execution_permission(conn, iteration, principal)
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


GOAL_MAX_CHARS = 1000


def _goal_locked_reason(iteration: sqlite3.Row) -> str | None:
    """研发完成确认、已发布或已中止后锁定目标描述，避免完成口径被改写。

    完成报告处于草稿（已提交但尚未确认研发完成）时仍可修改目标描述。
    """
    if iteration["status"] in ("DEV_DONE", "RELEASED", "ABORTED"):
        return "迭代已研发完成、已发布或已中止，目标描述已锁定；如需调整请重置迭代"
    return None


def can_edit_goal(principal, iteration: sqlite3.Row) -> bool:
    """按迭代状态收敛权限：草案/待评审允许创建者与项目管理角色，已通过/执行中仅项目管理角色。"""
    from ..auth import is_read_only
    if is_read_only(principal) or _goal_locked_reason(iteration):
        return False
    status = iteration["status"]
    if status in ("DRAFT", "PENDING_REVIEW"):
        return (principal.member_id == iteration["created_by"] or principal.is_admin
                or principal.has_authority(ROLE_REQUIREMENT_ADMIN))
    if status in ("APPROVED", "IN_EXECUTION"):
        return principal.is_admin or principal.has_authority(ROLE_REQUIREMENT_ADMIN)
    return False


def _goal_version_row(conn: sqlite3.Connection, row: sqlite3.Row) -> dict:
    from ..auth import member_summary
    return {
        "version_no": int(row["version_no"]),
        "goal_period": row["goal_period"],
        "editor": member_summary(conn, row["editor_member_id"]),
        "note": row["note"],
        "source": row["source"],
        "created_at": row["created_at"],
    }


def list_goal_versions(conn: sqlite3.Connection, iteration: sqlite3.Row) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM iteration_goal_versions WHERE iteration_id = ? ORDER BY version_no ASC",
        (iteration["id"],),
    ).fetchall()
    return [_goal_version_row(conn, row) for row in rows]


def _record_goal_version(conn: sqlite3.Connection, iteration: sqlite3.Row, goal_period: str | None,
                         editor_member_id: int | None, note: str, source: str) -> int:
    last = conn.execute(
        "SELECT COALESCE(MAX(version_no), 0) AS n FROM iteration_goal_versions WHERE iteration_id = ?",
        (iteration["id"],),
    ).fetchone()["n"]
    version_no = int(last) + 1
    conn.execute(
        "INSERT INTO iteration_goal_versions(project_id, iteration_id, version_no, goal_period, "
        "editor_member_id, note, source, created_at) VALUES(?,?,?,?,?,?,?,?)",
        (iteration["project_id"], iteration["id"], version_no, goal_period,
         editor_member_id, note, source, utcnow()),
    )
    return version_no


def update_goal_period(conn: sqlite3.Connection, principal, iteration: sqlite3.Row,
                       goal_period: str, source: str = "HUMAN") -> dict:
    """修改迭代目标描述：按状态收敛权限、写审计、保留版本，已通过/执行中通知执行主理。"""
    locked = _goal_locked_reason(iteration)
    if locked:
        raise ApiError("ITERATION_GOAL_LOCKED", locked, 409, {"status": iteration["status"]})

    text = str(goal_period or "").strip()
    if not text:
        raise ApiError("MISSING_FIELDS", "目标描述不能为空", 400, {"missing": ["goal_period"]})
    if len(text) > GOAL_MAX_CHARS:
        raise ApiError("GOAL_TOO_LONG", f"目标描述不得超过 {GOAL_MAX_CHARS} 字", 400,
                       {"max_chars": GOAL_MAX_CHARS})

    if not can_edit_goal(principal, iteration):
        # 非授权角色也要留审计；先提交再抛错，避免事务回滚把证据一起丢掉。
        audit(conn, iteration["project_id"], principal.member_id, "iteration_goal_update_denied",
              "iteration", iteration["iteration_no"], None,
              {"status": iteration["status"], "source": source,
               "requested_goal_period": text[:GOAL_MAX_CHARS]})
        conn.commit()
        raise ApiError("FORBIDDEN", "当前角色或迭代状态不允许修改目标描述", 403,
                       {"status": iteration["status"], "required_role": ["project_admin", "requirement_admin"]})
    previous = iteration["goal_period"]
    if previous == text:
        return {
            "iteration_no": iteration["iteration_no"],
            "goal_period": text,
            "previous_goal_period": previous,
            "version_no": None,
            "scope_changed": False,
            "changed": False,
            "history": list_goal_versions(conn, iteration),
        }

    exists = conn.execute(
        "SELECT 1 FROM iteration_goal_versions WHERE iteration_id = ? LIMIT 1",
        (iteration["id"],),
    ).fetchone()
    if not exists:
        _record_goal_version(conn, iteration, previous, iteration["created_by"],
                             "创建初始版本", iteration["submit_channel"] or "SYSTEM")

    version_no = _record_goal_version(conn, iteration, text, principal.member_id,
                                      "C15 修改目标描述" if source == "AGENT" else "修改目标描述", source)
    now = utcnow()
    conn.execute(
        "UPDATE iterations SET goal_period = ?, updated_at = ? WHERE id = ?",
        (text, now, iteration["id"]),
    )
    actor_extra: dict = {}
    if principal.is_agent:
        from ..auth import member_summary
        owner = member_summary(conn, principal.owner_member_id)
        actor_extra = {"agent": principal.display_name, "owner": owner["name"] if owner else None}
    audit(conn, iteration["project_id"], principal.member_id, "iteration_goal_update", "iteration",
          iteration["iteration_no"], {"goal_period": previous},
          {"goal_period": text, "version_no": version_no, "scope_changed": True,
           "source": source, **actor_extra})
    if iteration["status"] in ("APPROVED", "IN_EXECUTION") and iteration["executor_member_id"]:
        notify_executor(conn, iteration, "iteration_goal_updated",
                        f"迭代 {iteration['iteration_no']} 的目标描述已修改（v{version_no}），请按最新目标执行")
    fresh = get_iteration(conn, iteration["project_id"], iteration["iteration_no"])
    return {
        "iteration_no": iteration["iteration_no"],
        "goal_period": text,
        "previous_goal_period": previous,
        "version_no": version_no,
        "scope_changed": True,
        "changed": True,
        "history": list_goal_versions(conn, fresh),
    }


def _release_note_groups(payload: dict, *, required: bool = False) -> dict:
    """把更新说明归一为新增/修复/调整三组，并生成纯文本。

    required=True 时，缺省或三组全空一律拒绝：已发布迭代不得出现「已采用但正文为空」的更新说明。
    """
    note = payload.get("release_note") or {}
    if isinstance(note, str):
        note = {"text": note}
    if not isinstance(note, dict):
        raise ApiError("INVALID_RELEASE_NOTE", "更新说明须为分组对象或文本", 400)
    groups = {
        "add": [str(v).strip() for v in (note.get("add") or []) if str(v).strip()],
        "fix": [str(v).strip() for v in (note.get("fix") or []) if str(v).strip()],
        "adjust": [str(v).strip() for v in (note.get("adjust") or []) if str(v).strip()],
    }
    if required and not any(groups[key] for key in ("add", "fix", "adjust")):
        raise ApiError(
            "RELEASE_NOTE_REQUIRED",
            "更新说明不能为空：请在新增/修复/调整中至少填写一条",
            400,
            {"field": "release_note", "groups": ["add", "fix", "adjust"]},
        )
    groups["text"] = str(note.get("text") or "").strip() or _release_note_text(groups)
    return groups


def _release_note_has_content(groups: dict | None) -> bool:
    """更新说明是否至少有一条有效分组内容；纯文本不计入，避免空三组被标记为已采用。"""
    if not isinstance(groups, dict):
        return False
    return any(str(v).strip() for key in ("add", "fix", "adjust")
               for v in (groups.get(key) or []))


def _stored_release_note(raw: Any) -> dict:
    """把数据库中的更新说明归一为三组结构，保留原文与纯文本。"""
    note = raw if isinstance(raw, dict) else {}
    groups = {
        "add": [str(v).strip() for v in (note.get("add") or []) if str(v).strip()],
        "fix": [str(v).strip() for v in (note.get("fix") or []) if str(v).strip()],
        "adjust": [str(v).strip() for v in (note.get("adjust") or []) if str(v).strip()],
    }
    groups["text"] = str(note.get("text") or "").strip() or _release_note_text(groups)
    return groups


def _release_note_version_no(conn: sqlite3.Connection, iteration_id: int) -> int:
    row = conn.execute(
        "SELECT COALESCE(MAX(version_no), 0) AS n FROM iteration_release_note_versions "
        "WHERE iteration_id = ?",
        (iteration_id,),
    ).fetchone()
    return int(row["n"] if row else 0)


def _record_release_note_version(conn: sqlite3.Connection, iteration: sqlite3.Row, principal,
                                 content: dict, *, source: str, mode: str,
                                 reason: str | None = None) -> int:
    version_no = _release_note_version_no(conn, iteration["id"]) + 1
    owner_id = principal.owner_member_id if principal.is_agent else None
    conn.execute(
        "INSERT INTO iteration_release_note_versions(project_id, iteration_id, version_no, content, "
        "editor_member_id, editor_owner_member_id, mode, reason, source, created_at) "
        "VALUES(?,?,?,?,?,?,?,?,?,?)",
        (iteration["project_id"], iteration["id"], version_no, dump_json(content),
         principal.member_id, owner_id, mode, reason, source, utcnow()),
    )
    return version_no


def list_release_note_versions(conn: sqlite3.Connection, iteration: sqlite3.Row) -> list[dict]:
    from ..auth import member_summary

    rows = conn.execute(
        "SELECT * FROM iteration_release_note_versions WHERE iteration_id = ? "
        "ORDER BY version_no ASC",
        (iteration["id"],),
    ).fetchall()
    return [{
        "version_no": row["version_no"],
        "content": load_json(row["content"], {}),
        "editor": member_summary(conn, row["editor_member_id"]),
        "editor_owner": member_summary(conn, row["editor_owner_member_id"]),
        "mode": row["mode"],
        "is_agent_proxy": row["mode"] == "AGENT_PROXY",
        "reason": row["reason"],
        "source": row["source"],
        "at": row["created_at"],
    } for row in rows]


def _release_note_expected_version(payload: dict) -> int | None:
    raw = payload.get("expected_version_no")
    if raw is None or str(raw).strip() == "":
        return None
    try:
        return int(raw)
    except (TypeError, ValueError):
        raise ApiError("INVALID_RELEASE_NOTE_VERSION", "expected_version_no 必须为整数", 400,
                       {"field": "expected_version_no"})


def audit_release_note_failure(conn: sqlite3.Connection, principal, iteration_no: str,
                               exc: ApiError, *, reason: str | None = None) -> None:
    """订正失败也留审计：记录调用方、所属自然人、目标迭代与拒绝/冲突原因。"""
    owner = None
    if principal.is_agent and principal.owner_member_id:
        row = conn.execute("SELECT name FROM members WHERE id = ?",
                           (principal.owner_member_id,)).fetchone()
        owner = row["name"] if row else None
    audit(conn, principal.project_id, principal.member_id, "iteration_release_note_update_denied",
          "iteration", iteration_no,
          {"release_note": None},
          {"code": exc.code, "message": exc.message, "details": exc.details,
           "mode": "AGENT_PROXY" if principal.is_agent else "HUMAN",
           "agent_member_id": principal.member_id if principal.is_agent else None,
           "agent_name": principal.display_name if principal.is_agent else None,
           "owner_member_id": principal.owner_member_id if principal.is_agent else None,
           "owner_name": owner, "reason": reason, "at": utcnow()})


def update_release_note(conn: sqlite3.Connection, principal, iteration: sqlite3.Row,
                        payload: dict | None = None) -> sqlite3.Row:
    """订正已发布迭代的更新说明：界面与 Agent 通道共用同一套校验、版本与审计。"""
    payload = payload or {}
    if iteration["status"] != "RELEASED":
        raise ApiError("ITERATION_NOT_RELEASED", "只有已发布迭代可以订正更新说明", 409,
                       {"status": iteration["status"]})
    # 权限收敛：项目负责人或需求管理员；Agent 仍按自身角色与所属自然人角色交集判定。
    if not (principal.is_admin or principal.has_authority(ROLE_REQUIREMENT_ADMIN)):
        raise ApiError("FORBIDDEN", "只有项目负责人或需求管理员可以订正更新说明", 403,
                       {"required_role": [ROLE_ADMIN, ROLE_REQUIREMENT_ADMIN]})
    if payload.get("release_note") is None:
        raise ApiError("RELEASE_NOTE_REQUIRED", "须提交更新说明", 400,
                       {"field": "release_note"})
    groups = _release_note_groups(payload, required=True)
    reason = str(payload.get("reason") or "").strip()
    if not reason:
        raise ApiError("RELEASE_NOTE_REASON_REQUIRED", "订正更新说明必须填写原因", 400,
                       {"field": "reason"})
    current_version = _release_note_version_no(conn, iteration["id"])
    expected = _release_note_expected_version(payload)
    if expected is not None and expected != current_version:
        raise ApiError(
            "RELEASE_NOTE_VERSION_CONFLICT",
            "更新说明已被他人修改，请重新加载后再试",
            409,
            {"expected_version_no": expected, "current_version_no": current_version},
        )

    mode = "AGENT_PROXY" if principal.is_agent else "HUMAN"
    owner_id = principal.owner_member_id if principal.is_agent else None
    previous = _stored_release_note(load_json(iteration["release_note"], None))
    now = utcnow()
    conn.execute(
        "UPDATE iterations SET release_note = ?, release_note_generated_by = ?, "
        "release_note_generated_at = ?, release_note_adopted = 1, updated_at = ? WHERE id = ?",
        (dump_json(groups), principal.member_id, now, now, iteration["id"]),
    )
    # 完成报告内的更新说明副本同步刷新，避免详情页两处内容不一致。
    report = load_json(iteration["completion_report"], None)
    if isinstance(report, dict):
        report["release_note_draft"] = groups
        conn.execute("UPDATE iterations SET completion_report = ? WHERE id = ?",
                     (dump_json(report), iteration["id"]))
    version_no = _record_release_note_version(
        conn, iteration, principal, groups, source="CORRECTION", mode=mode, reason=reason,
    )
    owner_name = None
    if owner_id:
        row = conn.execute("SELECT name FROM members WHERE id = ?", (owner_id,)).fetchone()
        owner_name = row["name"] if row else None
    audit(conn, iteration["project_id"], principal.member_id, "iteration_release_note_update",
          "iteration", iteration["iteration_no"],
          {"release_note": previous, "version_no": current_version},
          {"release_note": groups, "version_no": version_no, "reason": reason,
           "mode": mode, "agent_member_id": principal.member_id if principal.is_agent else None,
           "agent_name": principal.display_name if principal.is_agent else None,
           "owner_member_id": owner_id, "owner_name": owner_name,
           "operator_member_id": principal.member_id, "operator_name": principal.display_name,
           "at": now})
    targets = [iteration["executor_member_id"], iteration["executor_owner_member_id"],
               iteration["released_by"], *requirement_admin_ids(conn, iteration["project_id"])]
    who = f"Agent {principal.display_name} 代 {owner_name or '所属自然人'}" \
        if principal.is_agent else principal.display_name
    message = (f"迭代 {iteration['iteration_no']} 的更新说明已由 {who} 订正（v{version_no}）：{reason}")
    notify(conn, iteration["project_id"], targets, "iteration_release_note_updated",
           message, "iteration", iteration["iteration_no"])
    memory_service.refresh_overview(conn, iteration["project_id"])
    return get_iteration(conn, iteration["project_id"], iteration["iteration_no"])


def submit_completion_report(conn: sqlite3.Connection, principal, iteration: sqlite3.Row,
                             payload: dict) -> sqlite3.Row:
    """提交完成报告草稿：不改状态、不算确认，等待责任主理 CONFIRM 收口。"""
    ensure_executor_present(iteration)
    assert_execution_permission(conn, iteration, principal)
    if iteration["status"] != "IN_EXECUTION":
        raise ApiError("ITERATION_CLOSED", "迭代不在执行中，不能提交完成报告", 409,
                       {"status": iteration["status"]})
    allowed = {iteration["executor_member_id"], iteration["executor_owner_member_id"]}
    if not principal.is_admin and principal.member_id not in allowed:
        raise ApiError("NOT_ITERATION_OWNER", "只有执行主理或责任主理可以提交完成报告", 403)
    report = _normalize_report(payload)
    if report is None:
        raise ApiError("INVALID_REPORT", "须提交完成报告", 400)
    review_decision, review_reason, review_memory_nos = memory_service.submission_memory_review(payload)
    note_groups = _release_note_groups(payload, required=True)
    diff_records, diff_summary = _apply_items_diff(conn, iteration, principal, payload)
    previous = load_json(iteration["completion_report"], None)
    now = utcnow()
    draft = _report_meta(report["markdown"])
    draft.update({
        "draft": True,
        "submitted_by": principal.member_id,
        "submitted_at": now,
        "release_note_draft": note_groups,
        "items_diff": diff_records,
        "diff_summary": diff_summary,
    })
    conn.execute(
        "UPDATE iterations SET completion_report = ?, report_removal_log = NULL, "
        "report_needs_resubmit = 0, updated_at = ? WHERE id = ?",
        (dump_json(draft), now, iteration["id"]),
    )
    # 报告与评估留痕同请求写入，任一步失败整体回滚，不产生「报告已交、评估待处理」中间态。
    memory_service.record_iteration_review(
        conn, principal, iteration, review_decision, review_reason, review_memory_nos,
    )
    audit(conn, iteration["project_id"], principal.member_id, "iteration_report_draft", "iteration",
          iteration["iteration_no"],
          {"chars": previous.get("chars") if isinstance(previous, dict) else None,
           "missing_sections": previous.get("missing_sections") if isinstance(previous, dict) else None,
           "draft": previous.get("draft") if isinstance(previous, dict) else None},
          {"chars": draft["chars"], "missing_sections": draft["missing_sections"], "draft": True,
           "release_note_groups": {k: len(v) for k, v in note_groups.items() if k != "text"},
           "diff_summary": diff_summary})
    return get_iteration(conn, iteration["project_id"], iteration["iteration_no"])


def confirm_completion(conn: sqlite3.Connection, principal, iteration: sqlite3.Row,
                       payload: dict | None = None) -> sqlite3.Row:
    """确认研发完成：全流程唯一一次状态变更。

    自然人本人确认记为 HUMAN；执行主理的 Agent 可代其所属自然人确认，但必须显式提供
    所属自然人的明确确认证据（owner_confirmed=true 且 owner_confirmation_note 非空），
    并记为 AGENT_PROXY，便于审计区分「代确认」与「本人点击」。
    确认前必须有完成报告且六节齐全，确认时原子写入报告定稿与更新说明。
    """
    payload = payload or {}
    ensure_executor_present(iteration)
    assert_execution_permission(conn, iteration, principal)
    # 幂等：已确认过则保留首次确认人、时间与审计，不再改写字段或重复记录。
    if iteration["completion_confirmed_by"]:
        return get_iteration(conn, iteration["project_id"], iteration["iteration_no"])
    if iteration["status"] != "IN_EXECUTION":
        raise ApiError("ITERATION_CLOSED", "迭代不在执行中，不能确认研发完成", 409,
                       {"status": iteration["status"]})
    # 兜底校验：历史数据或异常路径可能绕过 SUBMIT_REPORT 的评估写入，确认前必须已有评估留痕。
    if memory_service.get_iteration_review(conn, iteration["id"]) is None:
        raise ApiError(
            "MEMORY_REVIEW_REQUIRED",
            "该迭代还没有记忆评估留痕，不能确认研发完成；请重新 C3 SUBMIT_REPORT 并同时提交评估结论，"
            "历史数据可先 C6 EVALUATE 补录",
            409,
            {"missing": ["memory_review"], "hint": "C3 SUBMIT_REPORT 与记忆评估须同一次提交"},
        )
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

    raw_report = load_json(iteration["completion_report"], None)
    stored = raw_report if isinstance(raw_report, dict) else {}
    markdown = _report_markdown(raw_report) if raw_report else ""
    if not markdown.strip():
        raise ApiError("COMPLETION_REPORT_REQUIRED", "执行主理尚未提交完成报告，不能确认研发完成", 409,
                       {"hint": "执行主理尚未提交完成报告", "correct_flow": ["SUBMIT_REPORT", "CONFIRM"]})
    missing = report_missing_sections(markdown)
    if missing:
        raise ApiError("COMPLETION_REPORT_INCOMPLETE", "完成报告缺少小节，补齐后才能确认研发完成", 409,
                       {"missing_sections": [item["name"] for item in missing],
                        "missing_codes": [item["code"] for item in missing]})
    state = report_state(conn, iteration)
    if state["missing"]:
        raise ApiError("ITEM_DIFF_REQUIRED", "确认前须由执行主理逐条选择实现差异：一致或差异", 409,
                       {"missing": state["missing"]})
    if state["stale"]:
        raise ApiError("REPORT_OUTDATED", "完成报告提交后条目有新增或内容变化，请重新提交完成报告", 409,
                       {"reason": state["stale_reason"], "items_diff_summary": state["summary"]})

    draft_note = stored.get("release_note_draft")
    note_groups = draft_note if isinstance(draft_note, dict) else {}
    note_groups = {"add": list(note_groups.get("add") or []), "fix": list(note_groups.get("fix") or []),
                   "adjust": list(note_groups.get("adjust") or [])}
    note_groups["text"] = str((draft_note or {}).get("text") or "").strip() \
        if isinstance(draft_note, dict) else ""
    note_groups["text"] = note_groups["text"] or _release_note_text(note_groups)
    # 防复发：历史报告草稿可能来自校验上线前，确认时再次拦截空更新说明，避免写入空正文。
    if not _release_note_has_content(note_groups):
        raise ApiError(
            "RELEASE_NOTE_REQUIRED",
            "该迭代的完成报告没有有效更新说明，不能确认研发完成；请重新提交完成报告并补齐新增/修复/调整",
            409,
            {"field": "release_note", "hint": "重新 C3 SUBMIT_REPORT 并填写更新说明"},
        )

    now = utcnow()
    report = _report_meta(markdown)
    report.update({
        "draft": False,
        "submitted_by": stored.get("submitted_by"),
        "submitted_at": stored.get("submitted_at") or now,
        "confirmed_by": principal.member_id,
        "confirmed_at": now,
        "items_diff": state["items"],
        "diff_summary": state["summary"],
    })
    conn.execute(
        "UPDATE iterations SET status = 'DEV_DONE', stage = 'READY_RELEASE', ended_at = ?, "
        "completion_report = ?, report_removal_log = NULL, report_needs_resubmit = 0, "
        "release_note = ?, release_note_generated_by = ?, "
        "release_note_generated_at = ?, completion_confirmed_by = ?, completion_confirmed_at = ?, "
        "completion_confirm_mode = ?, completion_confirm_agent_member_id = ?, "
        "completion_confirm_owner_member_id = ?, completion_confirm_note = ?, updated_at = ? WHERE id = ?",
        (now, dump_json(report), dump_json(note_groups), principal.member_id, now,
         principal.member_id, now, mode, agent_member_id, owner_id, confirm_note, now, iteration["id"]),
    )
    cursor = conn.execute(
        "UPDATE work_items SET status = 'DONE', updated_at = ? WHERE iteration_id = ? AND status = 'SCHEDULED'",
        (now, iteration["id"]),
    )
    items_completed = max(0, cursor.rowcount or 0)
    audit(conn, iteration["project_id"], principal.member_id, "iteration_completion_confirm", "iteration",
          iteration["iteration_no"],
          {"status": iteration["status"], "stage": iteration["stage"],
           "has_report": bool(raw_report), "report_draft": bool(stored.get("draft"))},
          {"status": "DEV_DONE", "stage": "READY_RELEASE", "mode": mode,
           "confirmed_by": principal.member_id, "agent_member_id": agent_member_id,
           "owner_member_id": owner_id, "note": confirm_note, "confirmed_at": now,
           "report": {"chars": report["chars"], "missing_sections": report["missing_sections"],
                      "draft": False},
           "release_note_groups": {k: len(v) for k, v in note_groups.items() if k != "text"},
           "items_completed": items_completed, "diff_summary": state["summary"]})
    notify_project(conn, iteration["project_id"], "iteration_status",
                   f"迭代 {iteration['iteration_no']} 已研发完成，等待发布",
                   "iteration", iteration["iteration_no"])
    notify_admins(conn, iteration["project_id"], "iteration_waiting_release",
                  f"迭代 {iteration['iteration_no']} 已研发完成，等待发布",
                  "iteration", iteration["iteration_no"])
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
    state = report_state(conn, iteration)
    return {
        "iteration_no": iteration["iteration_no"],
        "has_report": bool(original or rows),
        "draft": bool(original.get("draft")) if isinstance(original, dict) else False,
        "release_note_draft": original.get("release_note_draft") if isinstance(original, dict) else None,
        "markdown": latest,
        "original_markdown": original_markdown,
        "chars": len(latest),
        "submitted_by": member_summary(conn, submitted_by_id),
        "submitted_at": original.get("submitted_at") if isinstance(original, dict) else None,
        "missing_sections": [item["name"] for item in missing],
        "missing_section_codes": [item["code"] for item in missing],
        "items": state["items"],
        "items_diff_summary": state["summary"],
        "diff_missing": state["missing"],
        "stale": state["stale"],
        "stale_reason": state["stale_reason"],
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


def _require_release_version(conn: sqlite3.Connection, iteration: sqlite3.Row,
                             payload: dict) -> str:
    """校验发布版本号：必填、长度上限、同项目内唯一；版本号只记录，不限制格式。"""
    raw = payload.get("release_version")
    version = str(raw).strip() if raw is not None else ""
    if not version:
        raise ApiError("RELEASE_VERSION_REQUIRED", "发布迭代必须填写发布版本号", 400,
                       {"field": "release_version"})
    if len(version) > RELEASE_VERSION_MAX_CHARS:
        raise ApiError(
            "RELEASE_VERSION_TOO_LONG",
            f"发布版本号不能超过 {RELEASE_VERSION_MAX_CHARS} 字符",
            400,
            {"field": "release_version", "max_chars": RELEASE_VERSION_MAX_CHARS,
             "value_chars": len(version)},
        )
    duplicate = conn.execute(
        "SELECT iteration_no FROM iterations WHERE project_id = ? AND status = 'RELEASED' "
        "AND release_version = ? AND id <> ? LIMIT 1",
        (iteration["project_id"], version, iteration["id"]),
    ).fetchone()
    if duplicate:
        raise ApiError("RELEASE_VERSION_DUPLICATED",
                       f"版本号 {version} 已被迭代 {duplicate['iteration_no']} 使用；"
                       "同一项目内发布版本号不可重复",
                       409, {"field": "release_version", "value": version,
                             "iteration_no": duplicate["iteration_no"]})
    return version


def release_iteration(conn: sqlite3.Connection, principal, iteration: sqlite3.Row,
                      payload: dict | None = None) -> sqlite3.Row:
    payload = payload or {}
    ensure_executor_present(iteration)
    if iteration["status"] != "DEV_DONE":
        raise ApiError("INVALID_ITERATION_STATUS", "只有研发完成的迭代可以发布", 409,
                       {"status": iteration["status"]})
    if not principal.is_admin:
        raise ApiError("FORBIDDEN", "只有项目负责人可以发布迭代", 403, {"required_role": [ROLE_ADMIN]})
    if principal.is_agent:
        owner_id = principal.owner_member_id
        if not owner_id:
            raise ApiError("FORBIDDEN", "Agent 缺少所属自然人，不能代为发布", 403)
        project = _project(conn, iteration["project_id"])
        if not project["allow_release_proxy"]:
            raise ApiError(
                "PROJECT_PROXY_RELEASE_DISABLED",
                "本项目未允许 Agent 代发布，需由项目负责人在界面发布",
                403,
                {"setting": "allow_release_proxy"},
            )
        if payload.get("owner_confirmed") is not True:
            raise ApiError("RELEASE_CONFIRMATION_REQUIRED",
                           "须项目负责人在会话中明确表示可以发布后，Agent 才能代为发布", 409)
        note = str(payload.get("owner_confirmation_note") or "").strip()
        if not note:
            raise ApiError("RELEASE_CONFIRMATION_REQUIRED", "代发布须记录项目负责人的明确确认表述", 400)
        mode, agent_member_id = "AGENT_PROXY", principal.member_id
    else:
        owner_id, agent_member_id, mode, note = None, None, "HUMAN", None
    release_version = _require_release_version(conn, iteration, payload)
    # 发布前必须有完成报告且六节齐全：以最新修订为准。
    stored = load_json(iteration["completion_report"], None) or {}
    latest = conn.execute(
        "SELECT markdown FROM iteration_report_revisions WHERE iteration_id = ? "
        "ORDER BY revision_no DESC LIMIT 1",
        (iteration["id"],),
    ).fetchone()
    markdown = latest["markdown"] if latest else (_report_markdown(stored) if stored else "")
    if not str(markdown or "").strip():
        raise ApiError("COMPLETION_REPORT_REQUIRED", "该迭代还没有完成报告，不能发布", 409,
                       {"hint": "执行主理尚未提交完成报告"})
    missing = report_missing_sections(markdown)
    if missing:
        raise ApiError("COMPLETION_REPORT_INCOMPLETE", "完成报告缺少小节，补齐后才能发布", 409,
                       {"missing_sections": [item["name"] for item in missing],
                        "missing_codes": [item["code"] for item in missing]})
    # 更新说明：RELEASE 入参优先并覆盖库中说明，未传则沿用当前说明；
    # 「三组至少一条」的校验针对最终采用的内容生效。
    if payload.get("release_note") is not None:
        note_groups = _release_note_groups(payload, required=True)
    else:
        note_groups = _stored_release_note(load_json(iteration["release_note"], None))
        if not _release_note_has_content(note_groups):
            raise ApiError(
                "RELEASE_NOTE_REQUIRED",
                "该迭代没有有效更新说明，不能发布；请先由执行主理提交含新增/修复/调整的完成报告",
                409,
                {"field": "release_note", "hint": "C3 SUBMIT_REPORT 时补齐更新说明后重新确认"},
            )
    current_note_version = _release_note_version_no(conn, iteration["id"])
    expected_note_version = _release_note_expected_version(payload)
    if expected_note_version is not None and expected_note_version != current_note_version:
        raise ApiError(
            "RELEASE_NOTE_VERSION_CONFLICT",
            "更新说明已被他人修改，请重新加载后再发布",
            409,
            {"expected_version_no": expected_note_version, "current_version_no": current_note_version},
        )
    now = utcnow()
    try:
        conn.execute(
            "UPDATE iterations SET status = 'RELEASED', stage = NULL, released_by = ?, released_at = ?, "
            "release_version = ?, release_mode = ?, release_agent_member_id = ?, release_owner_member_id = ?, "
            "release_confirmation_note = ?, release_note = ?, release_note_generated_by = ?, "
            "release_note_generated_at = ?, release_note_adopted = 1, updated_at = ? WHERE id = ?",
            (principal.member_id, now, release_version, mode, agent_member_id, owner_id, note,
             dump_json(note_groups), principal.member_id, now, now, iteration["id"]),
        )
    except sqlite3.IntegrityError:
        raise ApiError("RELEASE_VERSION_DUPLICATED",
                       f"版本号 {release_version} 已被使用；同一项目内发布版本号不可重复",
                       409, {"field": "release_version", "value": release_version})
    note_version_no = _record_release_note_version(
        conn, iteration, principal, note_groups, source="RELEASE", mode=mode,
    )
    audit(conn, iteration["project_id"], principal.member_id, "iteration_release", "iteration",
          iteration["iteration_no"],
          {"status": "DEV_DONE", "stage": iteration["stage"], "release_version": None},
          {"status": "RELEASED", "stage": None, "released_at": now, "release_version": release_version,
           "mode": mode, "agent_member_id": agent_member_id, "owner_member_id": owner_id, "note": note,
           "release_note": note_groups, "release_note_version_no": note_version_no,
           "release_note_adopted": True})
    notify_project(conn, iteration["project_id"], "iteration_status",
                   f"迭代 {iteration['iteration_no']} 已发布（版本 {release_version}），迭代闭环",
                   "iteration", iteration["iteration_no"])
    memory_service.refresh_overview(conn, iteration["project_id"])
    return get_iteration(conn, iteration["project_id"], iteration["iteration_no"])


def fix_release_version(conn: sqlite3.Connection, principal, iteration: sqlite3.Row,
                        payload: dict | None = None) -> sqlite3.Row:
    """带审计修正已发布迭代的发布版本号：仅项目负责人本人或其所属 Agent（开关开启）可操作。"""
    payload = payload or {}
    if iteration["status"] != "RELEASED":
        raise ApiError("ITERATION_NOT_RELEASED", "只有已发布迭代可以修正发布版本号", 409,
                       {"status": iteration["status"]})
    project = _project(conn, iteration["project_id"])
    owner_name = None
    if principal.is_agent:
        owner_id = principal.owner_member_id
        if not owner_id or ROLE_ADMIN not in principal.owner_roles:
            raise ApiError("FORBIDDEN", "只有项目负责人所属 Agent 可以代修正发布版本号", 403,
                           {"required_role": [ROLE_ADMIN]})
        if not project["allow_release_version_fix_proxy"]:
            raise ApiError(
                "PROJECT_PROXY_RELEASE_VERSION_FIX_DISABLED",
                "本项目未允许 Agent 代修正发布版本号，需由项目负责人在界面修正",
                403, {"setting": "allow_release_version_fix_proxy"},
            )
        if payload.get("owner_confirmed") is not True:
            raise ApiError("RELEASE_VERSION_FIX_CONFIRMATION_REQUIRED",
                           "须项目负责人在会话中明确表示可以修正后，Agent 才能代为修正", 409)
        note = str(payload.get("owner_confirmation_note") or "").strip()
        if not note:
            raise ApiError("RELEASE_VERSION_FIX_CONFIRMATION_REQUIRED",
                           "代修正须记录项目负责人的明确确认表述", 400)
        owner_row = conn.execute("SELECT name FROM members WHERE id = ?", (owner_id,)).fetchone()
        owner_name = owner_row["name"] if owner_row else None
        mode, agent_member_id, owner_member_id = "AGENT_PROXY", principal.member_id, owner_id
    else:
        if not principal.is_admin:
            raise ApiError("FORBIDDEN", "只有项目负责人可以修正发布版本号", 403,
                           {"required_role": [ROLE_ADMIN]})
        mode, agent_member_id, note = "HUMAN", None, None
        owner_member_id, owner_name = principal.member_id, principal.display_name
    reason = str(payload.get("reason") or "").strip()
    if not reason:
        raise ApiError("RELEASE_VERSION_REASON_REQUIRED", "修正发布版本号必须填写修正原因", 400,
                       {"field": "reason"})
    new_version = _require_release_version(conn, iteration, payload)
    old_version = iteration["release_version"] or None
    now = utcnow()
    try:
        conn.execute(
            "UPDATE iterations SET release_version = ?, updated_at = ? WHERE id = ?",
            (new_version, now, iteration["id"]),
        )
    except sqlite3.IntegrityError:
        raise ApiError("RELEASE_VERSION_DUPLICATED",
                       f"版本号 {new_version} 已被其他迭代使用；同一项目内发布版本号不可重复",
                       409, {"field": "release_version", "value": new_version})
    audit(conn, iteration["project_id"], principal.member_id, "iteration_release_version_fix",
          "iteration", iteration["iteration_no"],
          {"release_version": old_version},
          {"release_version": new_version, "old_version": old_version, "reason": reason,
           "mode": mode, "agent_member_id": agent_member_id,
           "agent_name": principal.display_name if principal.is_agent else None,
           "owner_member_id": owner_member_id, "owner_name": owner_name,
           "operator_member_id": principal.member_id, "operator_name": principal.display_name,
           "authorization_note": note,
           "allow_release_version_fix_proxy": bool(project["allow_release_version_fix_proxy"]),
           "at": now})
    return get_iteration(conn, iteration["project_id"], iteration["iteration_no"])


def _apply_abort(conn: sqlite3.Connection, principal, iteration: sqlite3.Row, reason: str,
                 *, mode: str, project: sqlite3.Row, agent_id: int | None = None,
                 owner_id: int | None = None, note: str | None = None) -> sqlite3.Row:
    """执行中止的共用路径：人工与 Agent 代中止共用同一套状态与条目处置规则。"""
    now = utcnow()
    aborted_items = [r["item_no"] for r in _item_rows(conn, iteration["id"])]
    conn.execute(
        "UPDATE iterations SET status = 'ABORTED', abort_reason = ?, aborted_by = ?, aborted_at = ?, "
        "abort_mode = ?, abort_agent_member_id = ?, abort_owner_member_id = ?, "
        "abort_confirmation_note = ?, abort_switch_state = ?, ended_at = ?, updated_at = ? WHERE id = ?",
        (reason, principal.member_id, now, mode, agent_id, owner_id, note,
         int(bool(project["allow_abort_proxy"])) if mode == "AGENT_PROXY" else None,
         now, now, iteration["id"]),
    )
    conn.execute(
        "UPDATE work_items SET status = 'PENDING', iteration_id = NULL, updated_at = ? "
        "WHERE iteration_id = ? AND status IN ('PENDING', 'SCHEDULED')",
        (now, iteration["id"]),
    )
    conn.execute(
        "UPDATE work_items SET status = 'VOIDED', iteration_id = NULL, updated_at = ? "
        "WHERE iteration_id = ? AND status = 'DONE'",
        (now, iteration["id"]),
    )
    owner = None
    if owner_id:
        row = conn.execute("SELECT name FROM members WHERE id = ?", (owner_id,)).fetchone()
        owner = row["name"] if row else None
    audit(conn, iteration["project_id"], principal.member_id, "iteration_abort", "iteration",
          iteration["iteration_no"], {"status": iteration["status"]},
          {"status": "ABORTED", "reason": reason, "items": aborted_items,
           "mode": mode, "agent_member_id": agent_id, "agent_name": principal.display_name,
           "owner_member_id": owner_id, "owner_name": owner,
           "authorization_note": note,
           "allow_abort_proxy": bool(project["allow_abort_proxy"]),
           "strategy_version": project["strategy_version"], "at": now})
    if mode == "AGENT_PROXY":
        message = (f"迭代 {iteration['iteration_no']} 已由 Agent 代 {owner or '所属自然人'} 中止：{reason}")
    else:
        message = f"迭代 {iteration['iteration_no']} 已中止：{reason}"
    notify_project(conn, iteration["project_id"], "iteration_status", message,
                   "iteration", iteration["iteration_no"])
    return get_iteration(conn, iteration["project_id"], iteration["iteration_no"])


def _audit_abort_denied(conn: sqlite3.Connection, principal, iteration: sqlite3.Row,
                        project: sqlite3.Row, payload: dict, exc: ApiError) -> None:
    """失败与拒绝的 Agent 代中止也留审计：记录调用方、目标迭代与拒绝原因。"""
    if not principal.is_agent:
        return
    owner_id = principal.owner_member_id
    owner = None
    if owner_id:
        row = conn.execute("SELECT name FROM members WHERE id = ?", (owner_id,)).fetchone()
        owner = row["name"] if row else None
    audit(conn, iteration["project_id"], principal.member_id, "iteration_abort_denied", "iteration",
          iteration["iteration_no"], {"status": iteration["status"]},
          {"code": exc.code, "message": exc.message,
           "requested_reason": str(payload.get("reason") or "")[:500],
           "agent_member_id": principal.member_id, "agent_name": principal.display_name,
           "owner_member_id": owner_id, "owner_name": owner,
           "authorization_note": str(payload.get("owner_confirmation_note") or "")[:500],
           "allow_abort_proxy": bool(project["allow_abort_proxy"]),
           "strategy_version": project["strategy_version"], "at": utcnow()})
    conn.commit()


def abort_iteration(conn: sqlite3.Connection, principal, iteration: sqlite3.Row, reason: str) -> sqlite3.Row:
    ensure_executor_present(iteration)
    if iteration["status"] in ("RELEASED", "ABORTED"):
        raise ApiError("ITERATION_CLOSED", "迭代已发布或已中止，不能再中止", 409, {"status": iteration["status"]})
    reason = (reason or "").strip()
    if not reason:
        raise ApiError("ABORT_REASON_REQUIRED", "中止须写明原因", 400)
    return _apply_abort(conn, principal, iteration, reason, mode="HUMAN",
                        project=_project(conn, iteration["project_id"]))


def agent_abort_iteration(conn: sqlite3.Connection, principal, iteration: sqlite3.Row,
                          payload: dict | None = None) -> sqlite3.Row:
    """Agent 代项目负责人中止非终态迭代：开关默认关闭，须显式授权原话并全程留痕。"""
    payload = payload or {}
    project = _project(conn, iteration["project_id"])
    try:
        if not principal.is_agent:
            raise ApiError("FORBIDDEN", "代中止仅限 Agent 凭据调用", 403)
        if not principal.is_admin:
            raise ApiError("FORBIDDEN", "只有项目负责人所属 Agent 可以代为中止迭代", 403,
                           {"required_role": [ROLE_ADMIN]})
        if not project["allow_abort_proxy"]:
            raise ApiError("AGENT_ABORT_DISABLED",
                           "本项目未允许 Agent 代为中止迭代，需由项目负责人在界面操作",
                           403, {"setting": "allow_abort_proxy"})
        if not principal.owner_member_id:
            raise ApiError("FORBIDDEN", "Agent 缺少所属自然人，不能代为中止", 403)
        if iteration["status"] in ("RELEASED", "ABORTED"):
            raise ApiError("ITERATION_CLOSED", "迭代已发布或已中止，不能再中止", 409,
                           {"status": iteration["status"]})
        reason = str(payload.get("reason") or "").strip()
        if not reason:
            raise ApiError("ABORT_REASON_REQUIRED", "中止须写明原因", 400)
        if payload.get("owner_confirmed") is not True:
            raise ApiError("ABORT_CONFIRMATION_REQUIRED",
                           "须项目负责人在会话中明确表示可以中止后，Agent 才能代为中止", 409)
        note = str(payload.get("owner_confirmation_note") or "").strip()
        if not note:
            raise ApiError("ABORT_CONFIRMATION_REQUIRED", "代中止须记录项目负责人的明确确认表述", 400)
        return _apply_abort(conn, principal, iteration, reason, mode="AGENT_PROXY", project=project,
                            agent_id=principal.member_id, owner_id=principal.owner_member_id,
                            note=note)
    except ApiError as exc:
        _audit_abort_denied(conn, principal, iteration, project, payload, exc)
        raise


def reassign_responsible(conn: sqlite3.Connection, principal, iteration: sqlite3.Row,
                         responsible_member_id: int, executor_member_id: int | None = None,
                         reason: str | None = None) -> sqlite3.Row:
    """换执行主理：只换人，不改状态、阶段、进展、条目与完成资料。项目负责人可随时发起。"""
    if not (principal.is_admin or principal.member_id == iteration["responsible_member_id"]):
        raise ApiError("FORBIDDEN", "只有项目负责人或现任责任主理可以更换执行主理", 403)
    if iteration["status"] not in ("APPROVED", "IN_EXECUTION", "DEV_DONE"):
        raise ApiError("INVALID_ITERATION_STATUS", "只有待执行、执行中或研发完成的迭代可以更换主理", 409,
                       {"status": iteration["status"]})
    responsible = conn.execute(
        "SELECT * FROM members WHERE id = ? AND project_id = ? AND kind = 'human'",
        (responsible_member_id, iteration["project_id"]),
    ).fetchone()
    if not responsible or not responsible["active"] or responsible["removed_at"] or responsible["deleted_at"]:
        raise ApiError("INVALID_RESPONSIBLE", "新责任主理须为项目内可用自然人", 400,
                       {"member_id": responsible_member_id})
    if ROLE_EXECUTOR not in effective_member_roles(conn, int(responsible["id"])):
        raise ApiError("INVALID_RESPONSIBLE", "新责任主理缺少执行角色", 400,
                       {"member_id": responsible_member_id})
    now = utcnow()
    before = {
        "responsible_member_id": iteration["responsible_member_id"],
        "executor_member_id": iteration["executor_member_id"],
        "executor_owner_member_id": iteration["executor_owner_member_id"],
        "suggested_agent_member_id": iteration["suggested_agent_member_id"],
    }
    if iteration["status"] == "APPROVED":
        # 尚未接取时只指定责任主理，实际执行者仍为空，等待本人或其名下 Agent 接取。
        conn.execute(
            "UPDATE iterations SET responsible_member_id = ?, executor_member_id = NULL, "
            "executor_owner_member_id = NULL, suggested_agent_member_id = NULL, executor_missing_at = NULL, "
            "executor_missing_reason = NULL, updated_at = ? WHERE id = ?",
            (int(responsible["id"]), now, iteration["id"]),
        )
        audit(conn, iteration["project_id"], principal.member_id, "iteration_responsible_assign", "iteration",
              iteration["iteration_no"], before,
              {"responsible_member_id": int(responsible["id"]), "responsible_name": responsible["name"],
               "reason": (reason or "").strip()})
        notify(conn, iteration["project_id"], [int(responsible["id"])], "iteration_status",
               f"迭代 {iteration['iteration_no']} 已指定你为责任主理，等待你或名下 Agent 接取",
               "iteration", iteration["iteration_no"])
        return get_iteration(conn, iteration["project_id"], iteration["iteration_no"])
    executor_id = executor_member_id or int(responsible["id"])
    executor = conn.execute("SELECT * FROM members WHERE id = ? AND project_id = ?",
                            (executor_id, iteration["project_id"])).fetchone()
    if not executor or not executor["active"] or executor["removed_at"] or executor["deleted_at"]:
        raise ApiError("INVALID_EXECUTOR", "实际执行者须为可用成员", 400, {"member_id": executor_id})
    if executor["kind"] == "agent" and executor["owner_member_id"] != responsible["id"]:
        raise ApiError("INVALID_EXECUTOR", "实际执行者须为责任主理本人或其名下 Agent", 400,
                       {"member_id": executor_id})
    if executor["kind"] == "human" and int(executor["id"]) != int(responsible["id"]):
        raise ApiError("INVALID_EXECUTOR", "自然人实际执行者只能是责任主理本人", 400,
                       {"member_id": executor_id})
    if ROLE_EXECUTOR not in effective_member_roles(conn, executor_id):
        raise ApiError("INVALID_EXECUTOR", "实际执行者缺少执行角色", 400, {"member_id": executor_id})
    suggested = executor_id if executor["kind"] == "agent" else None
    conn.execute(
        "UPDATE iterations SET responsible_member_id = ?, executor_member_id = ?, "
        "executor_owner_member_id = ?, suggested_agent_member_id = ?, executor_missing_at = NULL, "
        "executor_missing_reason = NULL, updated_at = ? WHERE id = ?",
        (int(responsible["id"]), executor_id, int(responsible["id"]), suggested, now, iteration["id"]),
    )
    after = {"responsible_member_id": int(responsible["id"]), "executor_member_id": executor_id,
             "executor_name": executor["name"], "responsible_name": responsible["name"],
             "reason": (reason or "").strip(), "suggested_agent_member_id": suggested}
    audit(conn, iteration["project_id"], principal.member_id, "iteration_executor_change", "iteration",
          iteration["iteration_no"], before, after)
    notify(conn, iteration["project_id"],
           [int(responsible["id"]), executor_id, iteration["executor_owner_member_id"]],
           "iteration_status",
           f"迭代 {iteration['iteration_no']} 已更换执行主理：{responsible['name']}"
           + (f"（实际执行：{executor['name']}）" if executor["kind"] == "agent" else ""),
           "iteration", iteration["iteration_no"])
    return get_iteration(conn, iteration["project_id"], iteration["iteration_no"])


def reset_iteration(conn: sqlite3.Connection, principal, iteration: sqlite3.Row,
                    reason: str | None = None) -> sqlite3.Row:
    """重置回待执行：状态回到已通过，清空执行信息与完成资料，条目统一回到已排期。"""
    if not principal.is_admin:
        raise ApiError("FORBIDDEN", "只有项目负责人可以重置迭代", 403)
    if iteration["status"] not in ("IN_EXECUTION", "DEV_DONE"):
        raise ApiError("INVALID_ITERATION_STATUS", "只有执行中或研发完成的迭代可以重置", 409,
                       {"status": iteration["status"]})
    now = utcnow()
    before = {
        "status": iteration["status"],
        "responsible_member_id": iteration["responsible_member_id"],
        "executor_member_id": iteration["executor_member_id"],
        "stage": iteration["stage"],
        "progress_text": iteration["progress_text"],
        "has_report": bool(iteration["completion_report"]),
        "completion_confirmed_by": iteration["completion_confirmed_by"],
    }
    conn.execute(
        "UPDATE iterations SET status = 'APPROVED', responsible_member_id = NULL, "
        "executor_member_id = NULL, executor_owner_member_id = NULL, suggested_agent_member_id = NULL, "
        "started_at = NULL, ended_at = NULL, stage = NULL, progress_text = NULL, "
        "progress_updated_at = NULL, progress_by_member_id = NULL, completion_report = NULL, "
        "report_removal_log = NULL, report_needs_resubmit = 0, "
        "completion_confirmed_by = NULL, completion_confirmed_at = NULL, completion_confirm_mode = NULL, "
        "completion_confirm_agent_member_id = NULL, completion_confirm_owner_member_id = NULL, "
        "completion_confirm_note = NULL, release_note = NULL, release_note_generated_by = NULL, "
        "release_note_generated_at = NULL, release_note_adopted = 0, release_mode = NULL, "
        "release_agent_member_id = NULL, release_owner_member_id = NULL, "
        "release_confirmation_note = NULL, released_by = NULL, released_at = NULL, "
        "executor_missing_at = NULL, executor_missing_reason = NULL, updated_at = ? WHERE id = ?",
        (now, iteration["id"]),
    )
    conn.execute(
        "UPDATE work_items SET status = 'SCHEDULED', updated_at = ? WHERE iteration_id = ?",
        (now, iteration["id"]),
    )
    audit(conn, iteration["project_id"], principal.member_id, "iteration_reset", "iteration",
          iteration["iteration_no"], before,
          {"status": "APPROVED", "reason": (reason or "").strip(),
           "items": [r["item_no"] for r in _item_rows(conn, iteration["id"])]})
    notify_project(conn, iteration["project_id"], "iteration_status",
                   f"迭代 {iteration['iteration_no']} 已被重置回待执行，可重新指派或接取",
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
    assert_execution_permission(conn, iteration, principal)
    if iteration["status"] != "IN_EXECUTION":
        raise ApiError("ITERATION_CLOSED", "只有执行中的迭代可以登记计划外条目", 409, {"status": iteration["status"]})
    if payload.get("agent_only") and principal.member_id != iteration["executor_member_id"]:
        raise ApiError("NOT_ITERATION_OWNER", "只有本迭代执行主理可以登记条目", 403)
    project = _project(conn, iteration["project_id"])
    # 迭代内新增统一理解为「池内创建 + 加入本轮」：来源只记成员或 Agent，计划内/临时加入由迭代条目侧标记。
    source = "AGENT" if principal.is_agent else "MEMBER"
    owner_id = principal.owner_member_id if principal.is_agent else None
    identity = submit_identity(principal, "MCP" if principal.is_agent else "NATURAL_API")
    start = conn.execute(
        "SELECT COALESCE(MAX(position), -1) + 1 AS p FROM iteration_items WHERE iteration_id = ?",
        (iteration["id"],),
    ).fetchone()["p"]
    # 池中已有条目：只做加入，不重复创建；执行中加入记为「临时加入」。
    existing_no = str(payload.get("item_no") or "").strip()
    if existing_no:
        existing = get_work_item(conn, iteration["project_id"], existing_no)
        if existing["iteration_id"] == iteration["id"]:
            return existing
        if existing["iteration_id"]:
            raise ApiError("ITEM_IN_OTHER_ITERATION", "该条目已属于其他迭代", 409,
                           {"item_no": existing_no, "iteration_id": existing["iteration_id"]})
        if existing["status"] not in ("PENDING", "SCHEDULED"):
            raise ApiError("ITEM_NOT_ADDABLE", "只有待处理或已排期的条目可以纳入迭代", 409,
                           {"item_no": existing_no, "status": existing["status"]})
        _link_items(conn, iteration["id"], [existing], reason_code="PLAN_OUT", extra=True,
                    start_position=int(start), identity=identity, schedule=True)
        audit(conn, iteration["project_id"], principal.member_id, "iteration_item_add_existing", "work_item",
              existing_no, {"iteration_id": existing["iteration_id"], "status": existing["status"]},
              {"iteration_id": iteration["id"], "status": "SCHEDULED", "reason_code": "PLAN_OUT",
               "channel": identity["channel"], "subject_type": identity["subject_type"]})
        notify_executor(conn, iteration, "iteration_item_added",
                        f"迭代 {iteration['iteration_no']} 临时加入条目 {existing_no}：{existing['title']}")
        return get_work_item(conn, iteration["project_id"], existing_no)
    from .pools import create_work_item
    item = create_work_item(
        conn, project, principal, payload, source=source, status="PENDING",
        owner_member_id=owner_id, identity=identity,
        audit_extra={"iteration_no": iteration["iteration_no"]},
    )
    _link_items(conn, iteration["id"], [item], reason_code="PLAN_OUT", extra=True,
                start_position=int(start), identity=identity, schedule=True)
    audit(conn, iteration["project_id"], principal.member_id, "iteration_item_add", "work_item",
          item["item_no"], None, {"iteration_no": iteration["iteration_no"], "source": source})
    notify_executor(conn, iteration, "iteration_item_added",
                    f"迭代 {iteration['iteration_no']} 新增条目 {item['item_no']}：{item['title']}")
    return get_work_item(conn, iteration["project_id"], item["item_no"])


def remove_iteration_item(conn: sqlite3.Connection, principal, iteration: sqlite3.Row, item_no: str,
                          reason: str | None = None) -> sqlite3.Row:
    """移出迭代条目（REQ-itera-0065）。

    边界：已研发完成/已发布/已中止的迭代禁止移出；条目已完成不可移出。已提交完成报告或进入
    验收阶段仍允许移出：人工（网页）移出只记录「报告提交后条目有变动」软提示，不强制重交；
    Agent 通道（C18）移出会把 report_needs_resubmit 置 1，强制在确认/发布前重新提交完成报告。
    权限：草案/待评审由迭代创建者、项目负责人、需求管理员操作；已通过/执行中仅项目负责人、
    需求管理员操作，执行主理只能发起移出请求。执行中移出会记录范围变更并通知执行主理。
    """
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
    if item["status"] == "DONE":
        raise ApiError("WORK_ITEM_LOCKED", "条目已完成，不能移出迭代", 409,
                       {"item_no": item_no, "status": item["status"]})
    is_manager = principal.is_admin or principal.has_authority(ROLE_REQUIREMENT_ADMIN)
    is_creator = iteration["created_by"] == principal.member_id
    if iteration["status"] in ("DRAFT", "PENDING_REVIEW"):
        allowed = is_manager or is_creator
    else:
        allowed = is_manager
    if not allowed:
        audit(conn, iteration["project_id"], principal.member_id, "iteration_item_remove_denied",
              "work_item", item_no,
              {"iteration_no": iteration["iteration_no"], "status": iteration["status"]},
              {"reason": "forbidden", "executor_request_only": principal.member_id in (
                  iteration["executor_member_id"], iteration["executor_owner_member_id"])})
        if principal.member_id in (iteration["executor_member_id"], iteration["executor_owner_member_id"]):
            raise ApiError("REMOVE_REQUEST_REQUIRED",
                           "执行主理只能发起移出请求，请由项目负责人或需求管理员执行移出", 403,
                           {"iteration_no": iteration["iteration_no"], "item_no": item_no})
        raise ApiError("FORBIDDEN", "当前角色无权移出该迭代条目", 403)
    scope_changed = iteration["status"] in ("APPROVED", "IN_EXECUTION")
    is_agent_channel = bool(principal.is_agent)
    conn.execute("DELETE FROM iteration_items WHERE iteration_id = ? AND item_no = ?", (iteration["id"], item_no))
    conn.execute(
        "UPDATE work_items SET status = 'PENDING', iteration_id = NULL, updated_at = ? WHERE id = ?",
        (utcnow(), item["id"]),
    )
    # 报告提交后移出：记录变动时间与条目编号；人工移出只做软提示，Agent 通道移出强制重交报告。
    needs_resubmit = bool(iteration["report_needs_resubmit"])
    removal_log: list[dict] = []
    if iteration["completion_report"]:
        removal_log = load_json(iteration["report_removal_log"], []) or []
        if not isinstance(removal_log, list):
            removal_log = []
        removal_log.append({
            "item_no": item_no,
            "title": item["title"],
            "at": utcnow(),
            "by_member_id": principal.member_id,
            "source": "AGENT" if is_agent_channel else "HUMAN",
            "reason": reason,
        })
        if is_agent_channel:
            needs_resubmit = True
        conn.execute(
            "UPDATE iterations SET report_removal_log = ?, report_needs_resubmit = ? WHERE id = ?",
            (dump_json(removal_log), 1 if needs_resubmit else 0, iteration["id"]),
        )
    if scope_changed:
        from ..store import append_scope_change
        append_scope_change(conn, iteration, "REMOVE", item_no, principal.member_id, reason)
        notify_executor(conn, iteration, "iteration_scope_change",
                        f"迭代 {iteration['iteration_no']} 移出条目 {item_no}：{item['title']}")
    audit(conn, iteration["project_id"], principal.member_id, "iteration_item_remove", "work_item",
          item_no, {"iteration_no": iteration["iteration_no"], "status": item["status"]},
          {"status": "PENDING", "scope_changed": scope_changed,
           "source": "AGENT" if is_agent_channel else "HUMAN",
           "report_removal": bool(iteration["completion_report"]),
           "report_removed_items": [e["item_no"] for e in removal_log],
           "report_needs_resubmit": needs_resubmit, "reason": reason})
    conn.execute("UPDATE iterations SET updated_at = ? WHERE id = ?", (utcnow(), iteration["id"]))
    return get_iteration(conn, iteration["project_id"], iteration["iteration_no"])
