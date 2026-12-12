"""把数据库行转换为前端与 MCP 共用的 JSON 结构。"""

from __future__ import annotations

import sqlite3

from .auth import Principal, is_read_only, member_summary
from .common import load_json
from .constants import (
    CHANNEL_LABELS,
    CHANNEL_UNKNOWN_LABEL,
    DELIVERY_PROGRESS_LABELS,
    FEEDBACK_STATUS_LABELS,
    IMPL_DIFF_LABELS,
    ITEM_STATUS_LABELS,
    ITEM_TYPE_LABELS,
    ITERATION_STATUS_LABELS,
    LEGACY_READONLY_ROLES,
    PRIORITY_BY_QUADRANT,
    QUADRANT_LABELS,
    REASON_LABELS,
    ROLE_LABELS,
    ROLE_REQUIREMENT_ADMIN,
    ROLE_REVIEWER,
    SOURCE_LABELS,
    STAGE_LABELS,
    SUBJECT_TYPE_LABELS,
    quadrant_of,
)
from .services import images as image_service
from .services import memory as memory_service
from .store import iteration_availability


def evaluation_row(conn: sqlite3.Connection, row: sqlite3.Row) -> dict:
    return {
        "evaluator": member_summary(conn, row["evaluator_member_id"]),
        "data": load_json(row["data"], {}),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }


def evaluations_for(conn: sqlite3.Connection, project_id: int, target_type: str, target_no: str) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM evaluations WHERE project_id = ? AND target_type = ? AND target_no = ? "
        "ORDER BY updated_at ASC",
        (project_id, target_type, target_no),
    ).fetchall()
    return [evaluation_row(conn, r) for r in rows]


def submitter_summary(conn: sqlite3.Connection, account_id: int | None,
                      creator_member_id: int | None = None) -> dict | None:
    if account_id:
        row = conn.execute(
            "SELECT id, username, display_name FROM accounts WHERE id = ?", (account_id,)
        ).fetchone()
        if row:
            return {"account_id": int(row["id"]), "username": row["username"],
                    "display_name": row["display_name"], "deleted": False}
    # 账号已删除：回落到当时的创建人成员快照，显示「原名称（已删除）」。
    if creator_member_id:
        member = member_summary(conn, creator_member_id)
        if member:
            return {"account_id": None, "username": None, "display_name": member["name"],
                    "deleted": True}
    return None


def channel_fields(conn: sqlite3.Connection, row) -> dict:
    """提交通道、主体类型与 Agent 所属自然人；历史为空时统一显示通道未知。"""
    channel = row["submit_channel"] if "submit_channel" in row.keys() else None
    subject = row["subject_type"] if "subject_type" in row.keys() else None
    owner_id = row["subject_owner_member_id"] if "subject_owner_member_id" in row.keys() else None
    return {
        "submit_channel": channel,
        "submit_channel_label": CHANNEL_LABELS.get(channel, CHANNEL_UNKNOWN_LABEL) if channel
        else CHANNEL_UNKNOWN_LABEL,
        "subject_type": subject,
        "subject_type_label": SUBJECT_TYPE_LABELS.get(subject, CHANNEL_UNKNOWN_LABEL) if subject
        else CHANNEL_UNKNOWN_LABEL,
        "subject_owner": member_summary(conn, owner_id),
    }


def feedback_row(conn: sqlite3.Connection, row: sqlite3.Row, with_evaluations: bool = True,
                 with_progress: bool = False) -> dict:
    data = {
        "feedback_no": row["feedback_no"],
        "title": row["title"],
        "description": row["description"],
        "screenshots": load_json(row["screenshots"], []),
        "images": image_service.images_for(conn, row["project_id"], "feedback", row["feedback_no"]),
        "contact": row["contact"],
        "environment": row["environment"],
        "source": row["source"],
        "source_label": SOURCE_LABELS.get(row["source"], row["source"]),
        "submitter": submitter_summary(conn, row["submitter_account_id"], row["creator_member_id"]),
        "status": row["status"],
        "status_label": FEEDBACK_STATUS_LABELS.get(row["status"], row["status"]),
        "close_reason": row["close_reason"],
        "closed_by": member_summary(conn, row["closed_by"]),
        "closed_at": row["closed_at"],
        "promoted_to": row["promoted_to"],
        "promoted_by": member_summary(conn, row["promoted_by"]),
        "promoted_at": row["promoted_at"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }
    data.update(channel_fields(conn, row))
    if with_evaluations:
        data["evaluations"] = evaluations_for(conn, row["project_id"], "feedback", row["feedback_no"])
    if with_progress:
        data["downstream"] = feedback_downstream(conn, row)
    return data


def work_item_row(conn: sqlite3.Connection, row: sqlite3.Row, with_evaluations: bool = True) -> dict:
    quadrant = quadrant_of(bool(row["importance"]), bool(row["urgency"]))
    iteration_no = None
    if row["iteration_id"]:
        it = conn.execute("SELECT iteration_no FROM iterations WHERE id = ?", (row["iteration_id"],)).fetchone()
        iteration_no = it["iteration_no"] if it else None
    data = {
        "item_no": row["item_no"],
        "type": row["type"],
        "type_label": ITEM_TYPE_LABELS.get(row["type"], row["type"]),
        "title": row["title"],
        "description": row["description"],
        "images": image_service.images_for(conn, row["project_id"], "work_item", row["item_no"]),
        "domain": row["domain"],
        "impact": row["impact"],
        "severity": row["severity"],
        "importance": bool(row["importance"]),
        "urgency": bool(row["urgency"]),
        "quadrant": quadrant,
        "quadrant_label": QUADRANT_LABELS[quadrant],
        "priority": PRIORITY_BY_QUADRANT[quadrant],
        "acceptance": row["acceptance"],
        "prereq_note": row["prereq_note"],
        "agent_summary": row["agent_summary"],
        "status": row["status"],
        "status_label": ITEM_STATUS_LABELS.get(row["status"], row["status"]),
        "source": row["source"],
        "source_label": SOURCE_LABELS.get(row["source"], row["source"]),
        "source_feedback": row["source_feedback"],
        "submitter": submitter_summary(conn, row["submitter_account_id"], row["creator_member_id"]),
        "merged_feedback": load_json(row["merged_feedback"], []),
        "merged_into": row["merged_into"],
        "iteration_no": iteration_no,
        "creator": member_summary(conn, row["creator_member_id"]),
        "owner": member_summary(conn, row["owner_member_id"]),
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
    }
    data.update(channel_fields(conn, row))
    if with_evaluations:
        data["evaluations"] = evaluations_for(conn, row["project_id"], "work_item", row["item_no"])
    return data


def feedback_related_items(conn: sqlite3.Connection, project_id: int,
                           feedback_no: str) -> list[sqlite3.Row]:
    """反馈关联条目：直接转正（source_feedback）或合并反馈后继承（merged_feedback 含该反馈）。"""
    return conn.execute(
        "SELECT * FROM work_items WHERE project_id = ? AND "
        "(source_feedback = ? OR merged_feedback LIKE ?) ORDER BY id ASC",
        (project_id, feedback_no, f'%"{feedback_no}"%'),
    ).fetchall()


def _item_iteration_row(conn: sqlite3.Connection, item: sqlite3.Row):
    if item["iteration_id"]:
        return conn.execute("SELECT * FROM iterations WHERE id = ?", (item["iteration_id"],)).fetchone()
    # 迭代中止后条目会解除 iteration_id，但仍可从 iteration_items 找回用于标注「迭代中止」。
    return conn.execute(
        "SELECT i.* FROM iteration_items ii JOIN iterations i ON i.id = ii.iteration_id "
        "WHERE i.project_id = ? AND ii.item_no = ? AND i.status = 'ABORTED' "
        "ORDER BY i.id DESC LIMIT 1",
        (item["project_id"], item["item_no"]),
    ).fetchone()


def _iteration_join_at(conn: sqlite3.Connection, iteration, item_no) -> str | None:
    if not iteration:
        return None
    row = conn.execute(
        "SELECT added_at FROM iteration_items WHERE iteration_id = ? AND item_no = ?",
        (iteration["id"], item_no),
    ).fetchone()
    return row["added_at"] if row else iteration["created_at"]


def _feedback_first_evaluation_at(conn: sqlite3.Connection, feedback) -> str | None:
    row = conn.execute(
        "SELECT MAX(updated_at) AS at FROM evaluations "
        "WHERE project_id = ? AND target_type = 'feedback' AND target_no = ?",
        (feedback["project_id"], feedback["feedback_no"]),
    ).fetchone()
    return row["at"] if row and row["at"] else None


def _downstream_timeline(conn: sqlite3.Connection, feedback, item, iteration) -> list[dict]:
    item_no = item["item_no"] if item is not None else feedback["promoted_to"]
    iteration_no = iteration["iteration_no"] if iteration else None
    aborted = bool(iteration and iteration["status"] == "ABORTED")
    entry_at = _iteration_join_at(conn, iteration, item_no) if iteration else None
    dev_done_at = iteration["completion_confirmed_at"] if iteration else None
    release_at = iteration["released_at"] if iteration and iteration["status"] == "RELEASED" else None
    eval_at = _feedback_first_evaluation_at(conn, feedback)
    promote_at = feedback["promoted_at"]

    def node(key, label, at, link_type, link_id, state, state_text=None):
        return {"key": key, "label": label, "at": at, "link_type": link_type,
                "link_id": link_id, "state": state, "state_text": state_text}

    return [
        node("submit", "提交", feedback["created_at"], "feedback", feedback["feedback_no"], "DONE"),
        node("evaluate", "评估", eval_at, "feedback", feedback["feedback_no"],
             "DONE" if eval_at else "PENDING"),
        node("promote", "转正", promote_at, "item" if item_no else None, item_no,
             "DONE" if promote_at else "PENDING"),
        node("iteration", "进入迭代", entry_at,
             "iteration" if iteration_no else None, iteration_no,
             "DONE" if entry_at else "PENDING"),
        node("dev_done", "开发完成", dev_done_at,
             "iteration" if iteration_no else None, iteration_no,
             "ABORTED" if aborted else ("DONE" if dev_done_at else "PENDING"),
             "迭代中止" if aborted else None),
        node("release", "发布", release_at,
             "iteration" if iteration_no else None, iteration_no,
             "DONE" if release_at else "PENDING", None if release_at else "未发布"),
    ]


def _downstream_item(conn: sqlite3.Connection, feedback, item) -> dict:
    iteration = _item_iteration_row(conn, item)
    iteration_status = iteration["status"] if iteration else None
    released = bool(iteration and iteration["status"] == "RELEASED")
    version = (iteration["release_version"] or "").strip() if released else ""
    released_at = iteration["released_at"] if released else None
    published = bool(released and version)
    merged_into = item["merged_into"]
    status = item["status"]

    if merged_into:
        progress_status, progress_label = "MERGED", "已合并"
    elif status == "CLOSED":
        progress_status, progress_label = "CLOSED", "已关闭"
    elif status == "VOIDED":
        progress_status, progress_label = "VOIDED", "已作废"
    elif status == "DONE":
        progress_status, progress_label = "DONE", "已完成"
    elif status == "SCHEDULED":
        if iteration_status == "IN_EXECUTION":
            progress_status, progress_label = "IN_EXECUTION", "开发中"
        else:
            progress_status, progress_label = "SCHEDULED", "已排入迭代"
    else:
        progress_status, progress_label = "PENDING", "待处理"

    # 交付进度筛选口径：与详情页下游闭环进度一致，只按条目/迭代/发布事实归类。
    if merged_into:
        delivery_status = "MERGED"
    elif status == "CLOSED":
        delivery_status = "CLOSED"
    elif status == "VOIDED":
        delivery_status = "VOIDED"
    elif published:
        delivery_status = "RELEASED"
    elif iteration_status == "ABORTED":
        delivery_status = "ABORTED"
    elif status == "DONE":
        delivery_status = "COMPLETED"
    elif status == "SCHEDULED" and iteration_status == "IN_EXECUTION":
        delivery_status = "IN_PROGRESS"
    else:
        delivery_status = "NOT_STARTED"

    iteration_no = iteration["iteration_no"] if iteration else None
    iteration_label = ITERATION_STATUS_LABELS.get(iteration_status, iteration_status) \
        if iteration_status else ""
    iteration_text = (f"迭代 {iteration_no}（{iteration_label}）" if iteration_label
                      else f"迭代 {iteration_no}") if iteration_no else "未排入迭代"

    if published:
        date_text = released_at[:10] if released_at else ""
        release_text = f"{version}（{date_text}）" if date_text else version
    elif released:
        release_text = "已发布 · 版本号未记录"
    else:
        release_text = "未发布"

    if merged_into:
        chain_text = f"{item['item_no']} 已合并至 {merged_into}"
    elif status == "CLOSED":
        chain_text = f"{item['item_no']} 已关闭 · 未发布"
    else:
        chain_text = f"{item['item_no']} {progress_label} · {iteration_text} · {release_text}"

    return {
        "item_no": item["item_no"],
        "title": item["title"],
        "type": item["type"],
        "type_label": ITEM_TYPE_LABELS.get(item["type"], item["type"]),
        "status": status,
        "status_label": ITEM_STATUS_LABELS.get(status, status),
        "progress_status": progress_status,
        "progress_status_label": progress_label,
        "delivery_status": delivery_status,
        "merged_into": merged_into,
        "iteration_no": iteration_no,
        "iteration_status": iteration_status,
        "iteration_status_label": iteration_label or None,
        "release_version": version or None,
        "released_at": released_at,
        "published": published,
        "chain_text": chain_text,
        "timeline": _downstream_timeline(conn, feedback, item, iteration),
    }


def _aggregate_delivery(entries: list[dict]) -> str:
    """多条目交付进度的固定优先级汇总。

    1. 全部已发布 → 已发布；
    2. 任一条目进行中 → 进行中；
    3. 既有终态又有未开始 → 进行中（部分完成）；
    4. 全部未开始 / 无关联条目 → 未开始；
    5. 剩余终态中至少一条已完成 → 已完成（合并/关闭/作废视为已闭环）；
    6. 全部为中止等剩余终态 → 已中止。
    """
    if not entries:
        return "NOT_STARTED"
    statuses = [entry["delivery_status"] for entry in entries]
    if all(status == "RELEASED" for status in statuses):
        return "RELEASED"
    unfinished = [status for status in statuses if status in ("NOT_STARTED", "IN_PROGRESS")]
    if any(status == "IN_PROGRESS" for status in statuses):
        return "IN_PROGRESS"
    if unfinished and len(unfinished) < len(statuses):
        return "IN_PROGRESS"
    if len(unfinished) == len(statuses):
        return "NOT_STARTED"
    if any(status == "COMPLETED" for status in statuses):
        return "COMPLETED"
    if any(status == "ABORTED" for status in statuses):
        return "ABORTED"
    return "COMPLETED"


def _delivery_compact(entries: list[dict], status: str) -> str:
    """详情页组合徽标使用的下游短摘要，例如「已发布 1.9.0」「已完成 2 条 · 未发布」。"""
    total = len(entries)
    if status == "RELEASED":
        versions: list[str] = []
        for entry in entries:
            version = (entry.get("release_version") or "").strip()
            if version and version not in versions:
                versions.append(version)
        if len(versions) == 1:
            return f"已发布 {versions[0]}"
        if len(versions) > 1:
            return f"已发布 {versions[0]} 等 {len(versions)} 个版本"
        return "已发布（版本未记录）"
    if status == "IN_PROGRESS":
        published = sum(1 for entry in entries if entry.get("published"))
        if published and total > 1:
            return f"进行中 · 已发布 {published}/{total} 条"
        return "进行中"
    if status == "COMPLETED":
        if total == 1:
            only = entries[0]
            if only["delivery_status"] == "MERGED":
                return f"已合并至 {only['merged_into']}"
            if only["delivery_status"] == "CLOSED":
                return "已关闭 · 未发布"
            if only["delivery_status"] == "VOIDED":
                return "已作废"
            return "已完成 · 未发布"
        return f"已完成 {total} 条 · 未发布"
    if status == "ABORTED":
        return "迭代中止"
    return "未开始"


def feedback_downstream(conn: sqlite3.Connection, feedback) -> dict:
    """沿「反馈→关联条目→迭代→发布」链路汇总下游闭环进度。"""
    items = feedback_related_items(conn, feedback["project_id"], feedback["feedback_no"])
    entries = [_downstream_item(conn, feedback, item) for item in items]
    total = len(entries)
    published = sum(1 for entry in entries if entry["published"])
    if total == 0:
        summary = "暂无关联条目"
        timeline = _downstream_timeline(conn, feedback, None, None)
    elif total == 1:
        summary = entries[0]["chain_text"]
        timeline = entries[0]["timeline"]
    else:
        summary = f"共 {total} 条，已发布 {published} 条 · {entries[0]['chain_text']}"
        timeline = None
    delivery_status = _aggregate_delivery(entries)
    return {
        "total": total,
        "published": published,
        "has_items": total > 0,
        "summary": summary,
        "delivery_status": delivery_status,
        "delivery_label": DELIVERY_PROGRESS_LABELS.get(delivery_status, delivery_status),
        "compact_summary": _delivery_compact(entries, delivery_status),
        "items": entries,
        "timeline": timeline,
    }


def strip_feedback_internal(data: dict) -> dict:
    """只读角色/客户侧视图隐藏内部备注、成员姓名、联系方式与评估意见。"""
    for key in ("evaluations", "promoted_by", "closed_by", "subject_owner", "submitter",
                "contact", "environment", "close_reason"):
        data.pop(key, None)
    return data


def strip_item_internal(data: dict) -> dict:
    for key in ("evaluations", "creator", "owner", "subject_owner", "submitter"):
        data.pop(key, None)
    return data


def iteration_items(conn: sqlite3.Connection, iteration_id: int) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM iteration_items WHERE iteration_id = ? ORDER BY position ASC, id ASC",
        (iteration_id,),
    ).fetchall()
    result = []
    from .services.iterations import source_changed_fields
    for join in rows:
        item = conn.execute(
            "SELECT * FROM work_items WHERE project_id = "
            "(SELECT project_id FROM iterations WHERE id = ?) AND item_no = ?",
            (iteration_id, join["item_no"]),
        ).fetchone()
        if not item:
            continue
        payload = work_item_row(conn, item, with_evaluations=False)
        payload["reason_code"] = join["reason_code"]
        payload["reason_label"] = REASON_LABELS.get(join["reason_code"], join["reason_code"])
        payload["is_extra"] = bool(join["is_extra"])
        payload["added_at"] = join["added_at"]
        payload["impl_diff"] = join["impl_diff"]
        payload["impl_diff_label"] = IMPL_DIFF_LABELS.get(join["impl_diff"], "未填写") \
            if join["impl_diff"] else "未填写"
        payload["impl_diff_note"] = join["impl_diff_note"]
        payload["impl_diff_at"] = join["impl_diff_at"]
        payload["impl_diff_by"] = member_summary(conn, join["impl_diff_by_member_id"])
        source_changed, source_fields = source_changed_fields(join, item)
        payload["source_changed"] = source_changed
        payload["source_change_fields"] = source_fields
        payload["submit_channel"] = join["submit_channel"]
        payload["submit_channel_label"] = (CHANNEL_LABELS.get(join["submit_channel"], CHANNEL_UNKNOWN_LABEL)
                                           if join["submit_channel"] else CHANNEL_UNKNOWN_LABEL)
        payload["subject_type"] = join["subject_type"]
        payload["subject_type_label"] = (SUBJECT_TYPE_LABELS.get(join["subject_type"], CHANNEL_UNKNOWN_LABEL)
                                         if join["subject_type"] else CHANNEL_UNKNOWN_LABEL)
        payload["subject_owner"] = member_summary(conn, join["subject_owner_member_id"])
        result.append(payload)
    return result


def _release_version_history(conn: sqlite3.Connection, row: sqlite3.Row) -> list[dict]:
    """发布版本号修正记录：来自审计，按时间正序，保留每次修正的原值、新值、原因与授权方式。"""
    records = conn.execute(
        "SELECT * FROM audit_logs WHERE project_id = ? AND action = 'iteration_release_version_fix' "
        "AND object_type = 'iteration' AND object_id = ? ORDER BY id ASC",
        (row["project_id"], row["iteration_no"]),
    ).fetchall()
    history = []
    for record in records:
        after = load_json(record["after_value"], {}) or {}
        operator = member_summary(conn, record["actor_member_id"])
        if not operator and record["actor_name"]:
            operator = {"member_id": None, "name": record["actor_name"]}
        history.append({
            "at": record["created_at"],
            "old_version": after.get("old_version"),
            "new_version": after.get("release_version"),
            "reason": after.get("reason"),
            "mode": after.get("mode"),
            "is_agent_proxy": after.get("mode") == "AGENT_PROXY",
            "operator": operator,
            "agent": member_summary(conn, after.get("agent_member_id")),
            "owner": member_summary(conn, after.get("owner_member_id")),
            "authorization_note": after.get("authorization_note"),
        })
    return history


def _release_note_history(conn: sqlite3.Connection, row: sqlite3.Row) -> list[dict]:
    """更新说明版本历史：发布采用与已发布订正均保留，按版本正序。"""
    records = conn.execute(
        "SELECT * FROM iteration_release_note_versions WHERE iteration_id = ? ORDER BY version_no ASC",
        (row["id"],),
    ).fetchall()
    history = []
    for record in records:
        editor = member_summary(conn, record["editor_member_id"])
        history.append({
            "version_no": record["version_no"],
            "content": load_json(record["content"], {}),
            "editor": editor,
            "editor_owner": member_summary(conn, record["editor_owner_member_id"]),
            "mode": record["mode"],
            "is_agent_proxy": record["mode"] == "AGENT_PROXY",
            "reason": record["reason"],
            "source": record["source"],
            "at": record["created_at"],
        })
    return history


def iteration_row(conn: sqlite3.Connection, row: sqlite3.Row, with_items: bool = True) -> dict:
    project = conn.execute("SELECT * FROM projects WHERE id = ?", (row["project_id"],)).fetchone()
    items = iteration_items(conn, row["id"]) if with_items else []
    # 条数统计独立于是否加载明细，避免列表接口（with_items=False）显示为 0。
    count_row = conn.execute(
        "SELECT COUNT(*) AS total, "
        "COALESCE(SUM(CASE WHEN is_extra = 0 THEN 1 ELSE 0 END), 0) AS planned, "
        "COALESCE(SUM(CASE WHEN is_extra = 1 THEN 1 ELSE 0 END), 0) AS extra "
        "FROM iteration_items WHERE iteration_id = ?",
        (row["id"],),
    ).fetchone()
    reviewer = member_summary(conn, row["reviewer_member_id"])
    reviewed_by = member_summary(conn, row["reviewed_by_member_id"] or row["reviewer_member_id"])
    executor = member_summary(conn, row["executor_member_id"])
    owner = member_summary(conn, row["executor_owner_member_id"])
    progress_by = member_summary(conn, row["progress_by_member_id"])
    completion_report = load_json(row["completion_report"], None)
    release_note = load_json(row["release_note"], None)
    note_history = _release_note_history(conn, row)
    report_markdown = ""
    if isinstance(completion_report, str):
        report_markdown = completion_report
    elif isinstance(completion_report, dict):
        report_markdown = completion_report.get("markdown") or completion_report.get("summary") or ""
    report_missing = completion_report.get("missing_sections") if isinstance(completion_report, dict) else []
    report_missing_codes = (completion_report.get("missing_codes")
                            if isinstance(completion_report, dict) else []) or []
    report_meta = {
        "has_report": bool(completion_report),
        "draft": bool(completion_report.get("draft")) if isinstance(completion_report, dict) else False,
        "chars": len(report_markdown or ""),
        "missing_sections": report_missing or [],
        "missing_codes": report_missing_codes,
        "stale": False,
        "stale_reason": "",
        "diff_missing": [],
        "diff_summary": None,
        "scope_removals": [],
        "scope_removal_warning": False,
        "resubmit_required": False,
    }
    if with_items or row["status"] in ("IN_EXECUTION", "DEV_DONE"):
        from .services.iterations import report_state
        state = report_state(conn, row)
        report_meta.update({
            "stale": state["stale"],
            "stale_reason": state["stale_reason"],
            "diff_missing": state["missing"],
            "diff_summary": state["summary"],
            "scope_removals": state.get("scope_removals", []),
            "scope_removal_warning": state.get("scope_removal_after_report", False),
            "resubmit_required": state.get("resubmit_required", False),
        })
    # 旧流程（两道门）只能在展示层兼容：历史上 complete 会额外写一条 iteration_complete 审计。
    legacy_completion_flow = bool(conn.execute(
        "SELECT 1 FROM audit_logs WHERE project_id = ? AND action = 'iteration_complete' "
        "AND object_type = 'iteration' AND object_id = ? LIMIT 1",
        (row["project_id"], row["iteration_no"]),
    ).fetchone())
    return {
        "iteration_no": row["iteration_no"],
        "project_key": project["project_key"] if project else None,
        "project_name": project["name"] if project else None,
        "images": (
            image_service.images_for(conn, row["project_id"], "iteration", row["iteration_no"])
            + image_service.images_for(conn, row["project_id"], "report", row["iteration_no"])
        ),
        "revision": row["revision"],
        "status": row["status"],
        "status_label": ITERATION_STATUS_LABELS.get(row["status"], row["status"]),
        "creation_path": row["creation_path"],
        "strategy_version": row["strategy_version"],
        "goal_period": row["goal_period"],
        "draft_notes": load_json(row["draft_notes"], []),
        "reviewer": reviewer,
        "review": {
            "conclusion": row["review_conclusion"],
            "comment": row["review_comment"],
            "reject_type": row["review_reject_type"],
            "at": row["review_at"],
            "mode": row["review_mode"] or ("HUMAN" if row["review_at"] else None),
            "agent": member_summary(conn, row["review_agent_member_id"]),
            "owner": member_summary(conn, row["review_owner_member_id"]),
            "reviewed_by": reviewed_by,
            "confirmation_note": row["review_confirmation_note"],
            "scope_changes": load_json(row["review_scope_changes"], []),
            "self_review": bool(
                row["review_at"] and reviewed_by and row["created_by"]
                and reviewed_by["member_id"] == row["created_by"]
            ),
        },
        "executor": executor,
        "executor_owner": owner,
        "responsible": member_summary(conn, row["responsible_member_id"] or row["executor_owner_member_id"]),
        "suggested_agent": member_summary(conn, row["suggested_agent_member_id"]),
        "availability": iteration_availability(conn, row),
        "executor_missing": bool(row["executor_missing_at"]),
        "executor_missing_at": row["executor_missing_at"],
        "executor_missing_reason": row["executor_missing_reason"],
        "started_at": row["started_at"],
        "ended_at": row["ended_at"],
        # 研发完成、发布、中止时间：列表与详情统一按这三个字段展示。
        "dev_completed_at": row["completion_confirmed_at"],
        "released_at": row["released_at"],
        # 发布人、发布方式以顶层字段回读，方便 C3/MCP 调用方直接读取；无值时为 null。
        "released_by": member_summary(conn, row["released_by"]),
        "release_mode": row["release_mode"] or ("HUMAN" if row["released_at"] else None),
        "aborted_at": row["aborted_at"],
        "release_version": row["release_version"],
        "release_version_history": _release_version_history(conn, row),
        "stage": row["stage"],
        "stage_label": STAGE_LABELS.get(row["stage"], row["stage"]) if row["stage"] else None,
        "progress": {
            "text": row["progress_text"],
            "updated_at": row["progress_updated_at"],
            "by": progress_by,
        },
        "completion": {
            "report": completion_report,
            "confirmed_by": member_summary(conn, row["completion_confirmed_by"]),
            "confirmed_at": row["completion_confirmed_at"],
            "confirm_mode": (row["completion_confirm_mode"]
                             or ("HUMAN" if row["completion_confirmed_by"] else None)),
            "is_agent_proxy": row["completion_confirm_mode"] == "AGENT_PROXY",
            "confirmed_agent": member_summary(conn, row["completion_confirm_agent_member_id"]),
            "confirmed_owner": member_summary(
                conn, row["completion_confirm_owner_member_id"] or row["executor_owner_member_id"]
            ),
            "confirm_note": row["completion_confirm_note"],
        },
        "has_report": bool(completion_report),
        "report_meta": report_meta,
        "legacy_completion_flow": legacy_completion_flow,
        "memory_review": memory_service.iteration_review_summary(conn, row),
        "release_note": {
            "content": release_note,
            "generated_by": member_summary(conn, row["release_note_generated_by"]),
            "generated_at": row["release_note_generated_at"],
            "adopted": bool(row["release_note_adopted"]),
            "version_no": len(note_history),
            "history": note_history,
        } if release_note else None,
        "release": {
            "released_by": member_summary(conn, row["released_by"]),
            "released_at": row["released_at"],
            "version": row["release_version"],
            "mode": row["release_mode"] or ("HUMAN" if row["released_at"] else None),
            "is_agent_proxy": row["release_mode"] == "AGENT_PROXY",
            "agent": member_summary(conn, row["release_agent_member_id"]),
            "owner": member_summary(conn, row["release_owner_member_id"]),
            "confirmation_note": row["release_confirmation_note"],
        },
        "abort": {
            "reason": row["abort_reason"],
            "aborted_by": member_summary(conn, row["aborted_by"]),
            "aborted_at": row["aborted_at"],
            "mode": row["abort_mode"] or ("HUMAN" if row["aborted_at"] else None),
            "is_agent_proxy": row["abort_mode"] == "AGENT_PROXY",
            "agent": member_summary(conn, row["abort_agent_member_id"]),
            "owner": member_summary(conn, row["abort_owner_member_id"]),
            "confirmation_note": row["abort_confirmation_note"],
            "allow_abort_proxy": (None if row["abort_switch_state"] is None
                                  else bool(row["abort_switch_state"])),
        },
        "created_by": member_summary(conn, row["created_by"]),
        "created_at": row["created_at"],
        "counts": {
            "total": int(count_row["total"]),
            "planned": int(count_row["planned"]),
            "extra": int(count_row["extra"]),
        },
        "items": items,
        "takeable": row["status"] == "APPROVED",
        "submit_channel": row["submit_channel"],
        "submit_channel_label": (CHANNEL_LABELS.get(row["submit_channel"], CHANNEL_UNKNOWN_LABEL)
                                 if row["submit_channel"] else CHANNEL_UNKNOWN_LABEL),
        "subject_type": row["subject_type"],
        "subject_type_label": (SUBJECT_TYPE_LABELS.get(row["subject_type"], CHANNEL_UNKNOWN_LABEL)
                               if row["subject_type"] else CHANNEL_UNKNOWN_LABEL),
        "subject_owner": member_summary(conn, row["subject_owner_member_id"]),
    }


def project_row(row: sqlite3.Row) -> dict:
    return {
        "project_key": row["project_key"],
        "name": row["name"],
        "timezone": row["timezone"],
        "strategy_version": row["strategy_version"],
        "status": row["status"],
        "access_mode": row["access_mode"],
        "allow_iteration_review_proxy": bool(row["allow_iteration_review_proxy"]),
        "allow_completion_confirm_proxy": bool(row["allow_completion_confirm_proxy"]),
        "allow_release_proxy": bool(row["allow_release_proxy"]),
        "allow_self_review": bool(row["allow_self_review"]),
        "allow_abort_proxy": bool(row["allow_abort_proxy"]),
        "allow_agent_feedback_promote": bool(row["allow_agent_feedback_promote"]),
        "allow_agent_feedback_close": bool(row["allow_agent_feedback_close"]),
        "allow_release_version_fix_proxy": bool(row["allow_release_version_fix_proxy"]),
        "allow_public_attachment_upload": bool(row["allow_public_attachment_upload"]),
        "has_feedback_secret": bool(row["feedback_secret"]),
        "created_at": row["created_at"],
    }


def member_row(conn: sqlite3.Connection, row: sqlite3.Row) -> dict:
    data = member_summary(conn, row["id"]) or {}
    data["active"] = bool(row["active"])
    data["client_id"] = row["client_id"]
    stored = [r for r in load_json(row["roles"], []) if r not in LEGACY_READONLY_ROLES]
    data["stored_roles"] = stored
    if row["kind"] == "agent" and row["owner_member_id"]:
        # Agent 界面只显示当前生效的角色：自身角色 ∩ 所属自然人当前角色，失权后即时消失。
        owner = conn.execute("SELECT roles FROM members WHERE id = ?", (row["owner_member_id"],)).fetchone()
        owner_roles = [r for r in (load_json(owner["roles"], []) if owner else [])
                       if r not in LEGACY_READONLY_ROLES]
        data["roles"] = [r for r in stored if r == "agent_member" or r in owner_roles]
    else:
        data["roles"] = stored
    data["role_labels"] = [ROLE_LABELS.get(r, r) for r in data["roles"]]
    data["created_at"] = row["created_at"]
    return data


def available_actions(principal: Principal, iteration: dict) -> list[str]:
    status = iteration["status"]
    actions: list[str] = []
    # 缺人只做提醒，不隐藏任何处置入口；换主理、重置、中止常驻。
    is_executor = iteration.get("executor") and iteration["executor"]["member_id"] == principal.member_id
    is_owner = iteration.get("executor_owner") and iteration["executor_owner"]["member_id"] == principal.member_id
    is_creator = iteration.get("created_by") and iteration["created_by"]["member_id"] == principal.member_id
    if status == "DRAFT":
        if is_creator or principal.is_admin or principal.has(ROLE_REQUIREMENT_ADMIN):
            actions.append("SUBMIT_REVIEW")
            actions.append("ADD_ITEMS")
    if status == "PENDING_REVIEW":
        if principal.is_admin or principal.has(ROLE_REVIEWER):
            actions.append("REVIEW")
        if is_creator or principal.is_admin or principal.has(ROLE_REQUIREMENT_ADMIN):
            actions.append("ADD_ITEMS")
    if status == "APPROVED" and (principal.is_admin or principal.has("executor")):
        actions.append("TAKE")
    if status == "IN_EXECUTION":
        completion = iteration.get("completion") or {}
        # 研发完成确认只需一次：已写入确认后不再下发入口，避免重复点击覆盖首次确认时间。
        if (is_executor or is_owner) and not completion.get("confirmed_by"):
            actions.append("SUBMIT_REPORT")
        if is_owner and not completion.get("confirmed_by"):
            actions.append("CONFIRM_COMPLETION")
        if is_executor or is_owner:
            actions.append("SWITCH_STAGE")
        # 责任主理确认完成前都能新增条目或加入池内条目；加入后需重新提交完成报告。
        if (is_executor or is_owner) and not completion.get("confirmed_by"):
            actions.append("ADD_ITEMS")
        if not is_read_only(principal):
            actions.append("WRITE_PROGRESS")
            actions.append("ADD_ITEM")
    if status == "DEV_DONE" and principal.is_admin:
        actions.append("RELEASE")
    if (status in ("DEV_DONE", "RELEASED") and iteration.get("has_report")
            and not principal.is_agent and (principal.is_admin or is_executor or is_owner)):
        actions.append("REVISE_REPORT")
    # 目标描述：草案/待评审允许创建者与项目管理角色；已通过/执行中仅项目管理角色。
    goal_locked = status in ("DEV_DONE", "RELEASED", "ABORTED")
    if not is_read_only(principal) and not goal_locked:
        if status in ("DRAFT", "PENDING_REVIEW"):
            if is_creator or principal.is_admin or principal.has_authority(ROLE_REQUIREMENT_ADMIN):
                actions.append("EDIT_GOAL")
        elif status in ("APPROVED", "IN_EXECUTION"):
            if principal.is_admin or principal.has_authority(ROLE_REQUIREMENT_ADMIN):
                actions.append("EDIT_GOAL")
    if principal.is_admin:
        if status in ("APPROVED", "IN_EXECUTION", "DEV_DONE"):
            actions.append("REASSIGN")
        if status in ("IN_EXECUTION", "DEV_DONE"):
            actions.append("RESET")
        if status in ("DRAFT", "PENDING_REVIEW", "APPROVED", "IN_EXECUTION", "DEV_DONE"):
            actions.append("ABORT")
        # 发布版本号修正仅项目负责人本人可操作（Agent 代修正走 C19）。
        if status == "RELEASED":
            actions.append("FIX_RELEASE_VERSION")
    # 更新说明订正：项目负责人或需求管理员本人；Agent 通道走 C3 UPDATE_RELEASE_NOTE。
    if (status == "RELEASED" and not principal.is_agent
            and (principal.is_admin or principal.has_authority(ROLE_REQUIREMENT_ADMIN))):
        actions.append("REVISE_RELEASE_NOTE")
    return actions
