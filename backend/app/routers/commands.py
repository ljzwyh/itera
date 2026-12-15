"""Agent 二十条命令：C1 池评估（kind=FEEDBACK / WORKITEM）、C2 创建迭代、C3 执行迭代、
C4 迭代条目登记、C5 更新进展说明、C6 项目记忆、C7 使用教程、C8 反馈清单查询、
C9 需求/BUG 清单查询、C10 反馈代提交、C11 需求/BUG 代提交、C12 修改条目内容、
C13 通知查询、C14 迭代条目设计信息完备度检查、C15 修改迭代目标描述、C16 反馈转正、
C17 条目生命周期（action=CLOSE / REOPEN / MERGE）、C18 移出迭代、C19 修正发布版本号、
C20 附件上传。

这里只做参数整理与权限入口，业务规则全部在 services 层。
"""

from __future__ import annotations

import asyncio
import logging
import sqlite3
from collections import defaultdict

from fastapi import APIRouter, Depends

from ..auth import Principal, can_take, current_principal, has_functional_role, is_read_only
from ..common import ApiError, dump_json, load_json, utcnow
from ..config import (
    AGENT_CONCURRENCY,
    AGENT_DOC_VERSION,
    AGENT_TOOL_COUNT,
    APP_VERSION,
    PROJECT_CONCURRENCY,
)
from ..constants import (
    CLOSE_REASONS,
    DELIVERY_PROGRESS_LABELS,
    DELIVERY_PROGRESS_ORDER,
    FEEDBACK_STATUS_LABELS,
    ITEM_STATUS_LABELS,
    ITEM_TYPE_LABELS,
    ITERATION_STATUS_LABELS,
    OPEN_ITERATION_STATUSES,
    ROLE_ADMIN,
    ROLE_EXECUTOR,
    ROLE_REQUIREMENT_ADMIN,
    ROLE_REVIEWER,
    SOURCE_LABELS,
)
from ..database import get_db
from ..presenters import feedback_row, iteration_row, work_item_row
from ..services import agent_docs
from ..services import design_check
from ..services import images as image_service
from ..services import pools
from ..services import iterations as iteration_service
from ..services import memory as memory_service
from ..services import versions as version_service
from ..store import audit, get_feedback, get_iteration_by_no, get_work_item

router = APIRouter()

_agent_locks: dict[str, asyncio.Semaphore] = defaultdict(lambda: asyncio.Semaphore(AGENT_CONCURRENCY))
_project_locks: dict[int, asyncio.Semaphore] = defaultdict(lambda: asyncio.Semaphore(PROJECT_CONCURRENCY))


def _ok(data, replayed: bool = False):
    return {"ok": True, "data": data, "replayed": replayed}


def _require_agent(principal: Principal) -> None:
    if not principal.is_agent:
        raise ApiError("FORBIDDEN", "该命令仅限 Agent 凭据调用", 403)


def _require_agent_role(principal: Principal, *roles: str) -> None:
    if principal.is_admin or any(principal.has_authority(r) for r in roles):
        return
    raise ApiError("FORBIDDEN", "Agent 缺少执行该命令的角色", 403, {"required_role": list(roles)})


def _reject_read_only_agent(principal: Principal) -> None:
    # 项目成员无功能角色即只读；反馈提交（C10）是唯一例外，不经过此判定。
    if is_read_only(principal):
        raise ApiError("FORBIDDEN", "项目成员无功能角色，仅可查看，不能执行该命令", 403,
                       {"required_role": "功能角色（含提交者）"})


def _idem(conn: sqlite3.Connection, principal: Principal, scope: str, key: str, fn):
    key = str(key or "").strip()
    if not key:
        raise ApiError("IDEMPOTENCY_KEY_REQUIRED", "命令必须携带 idempotency_key", 400)
    row = conn.execute(
        "SELECT response FROM idempotency_keys WHERE project_id = ? AND scope = ? AND idem_key = ?",
        (principal.project_id, scope, key),
    ).fetchone()
    if row:
        return load_json(row["response"], {}), True
    result = fn()
    conn.execute(
        "INSERT INTO idempotency_keys(project_id, actor_member_id, idem_key, scope, response, created_at) "
        "VALUES(?,?,?,?,?,?)",
        (principal.project_id, principal.member_id, key, scope, dump_json(result), utcnow()),
    )
    return result, False


def _iteration_for_agent(conn: sqlite3.Connection, principal: Principal, iteration_no: str) -> sqlite3.Row:
    iteration = get_iteration_by_no(conn, iteration_no)
    if iteration["project_id"] != principal.project_id:
        raise ApiError("PROJECT_MISMATCH", "迭代不属于当前项目", 403)
    return iteration


def _assert_executor(principal: Principal, iteration: sqlite3.Row) -> None:
    if principal.member_id != iteration["executor_member_id"]:
        raise ApiError("NOT_ITERATION_OWNER", "只有本迭代执行主理可以执行该操作", 403)


def _attach_images(conn: sqlite3.Connection, principal: Principal, image_ids, owner_type: str,
                   owner_no: str) -> list[dict]:
    """把 C20 暂存附件挂到目标对象；image_ids 为空时不做任何事。"""
    return image_service.attach_images(
        conn, principal.project_id, owner_type, owner_no, image_ids or [], principal.member_id
    )


def _attachment_ids(payload: dict) -> list[str]:
    """合并 attachment_ids 与兼容字段 image_ids，去重并保持顺序。"""
    ordered: list[str] = []
    for key in ("attachment_ids", "image_ids"):
        for raw in payload.get(key) or []:
            image_id = str(raw or "").strip()
            if image_id and image_id not in ordered:
                ordered.append(image_id)
    return ordered


def _paging(page, page_size) -> tuple[int, int]:
    try:
        page_no = int(page or 1)
    except (TypeError, ValueError):
        page_no = 1
    try:
        size = int(page_size or 20)
    except (TypeError, ValueError):
        size = 20
    return max(1, page_no), max(1, min(50, size))


def _resolve_choice(raw, labels: dict[str, str], error_code: str, name: str) -> str | None:
    """筛选值同时接受英文代码与中文展示名；空值与「全部」表示不过滤。"""
    text = str(raw or "").strip()
    if not text or text.upper() in ("ALL", "全部"):
        return None
    if text.upper() in labels:
        return text.upper()
    for code, label in labels.items():
        if text == label:
            return code
    allowed = " / ".join(f"{code}（{label}）" for code, label in labels.items())
    raise ApiError(error_code, f"{name}只能是：{allowed}", 400, {"allowed": list(labels)})


def _stamp(created_at) -> str:
    return str(created_at or "")[:16].replace("T", " ")


def _like(term: str) -> str:
    return f"%{term}%"


_POOL_KIND_ALIASES = {"反馈": "FEEDBACK", "需求": "WORKITEM", "缺陷": "WORKITEM", "条目": "WORKITEM"}


def _resolve_pool_kind(raw) -> str:
    """C1 池评估的 kind：接受 FEEDBACK / WORKITEM 与常用中文别名。"""
    text = str(raw or "").strip()
    if text.upper() in ("FEEDBACK", "WORKITEM"):
        return text.upper()
    if text in _POOL_KIND_ALIASES:
        return _POOL_KIND_ALIASES[text]
    raise ApiError("INVALID_KIND", "kind 只能是 FEEDBACK 或 WORKITEM", 400,
                   {"allowed": ["FEEDBACK", "WORKITEM"]})


@router.post("/commands/c1")
async def c1(payload: dict, principal: Principal = Depends(current_principal),
             conn: sqlite3.Connection = Depends(get_db)):
    """C1 池评估：kind=FEEDBACK 评估反馈池，kind=WORKITEM 评估需求/BUG 池。"""
    _require_agent(principal)
    _reject_read_only_agent(principal)
    kind = _resolve_pool_kind(payload.get("kind"))

    def run():
        items = payload.get("items")
        if not isinstance(items, list) or not items:
            raise ApiError("MISSING_ITEMS", "C1 需要 items 数组", 400)
        results = []
        if kind == "FEEDBACK":
            for entry in items:
                no = str(entry.get("feedback_no") or "")
                if not no:
                    raise ApiError("MISSING_FEEDBACK_NO", "每条评估须包含 feedback_no", 400)
                try:
                    get_feedback(conn, principal.project_id, no)
                except ApiError:
                    raise ApiError("TARGET_NOT_FOUND", f"反馈 {no} 不存在", 404, {"target_no": no})
                values = pools.evaluate(conn, principal, "feedback", no, entry.get("evaluation") or {})
                results.append({"feedback_no": no, "evaluations": values})
        else:
            for entry in items:
                no = str(entry.get("item_no") or "")
                if not no:
                    raise ApiError("MISSING_ITEM_NO", "每条评估须包含 item_no", 400)
                try:
                    get_work_item(conn, principal.project_id, no)
                except ApiError:
                    raise ApiError("TARGET_NOT_FOUND", f"条目 {no} 不存在", 404, {"target_no": no})
                values = pools.evaluate(conn, principal, "work_item", no, entry.get("evaluation") or {})
                results.append({"item_no": no, "evaluations": values})
        return {"command": "C1", "command_name": "池评估", "kind": kind, "results": results}

    async with _agent_locks[principal.member["client_id"]], _project_locks[principal.project_id]:
        data, replayed = _idem(conn, principal, f"c1_{kind.lower()}", payload.get("idempotency_key"), run)
    return _ok(data, replayed)


@router.post("/commands/c2")
async def c2(payload: dict, principal: Principal = Depends(current_principal),
             conn: sqlite3.Connection = Depends(get_db)):
    _require_agent(principal)
    _require_agent_role(principal, ROLE_EXECUTOR, ROLE_REQUIREMENT_ADMIN, ROLE_ADMIN)

    def run():
        iteration, warnings = iteration_service.create_agent_draft(
            conn, principal, principal.project, payload
        )
        data = iteration_row(conn, iteration)
        data["warnings"] = warnings
        data["command"] = "C2"
        data["command_name"] = "创建迭代"
        return data

    async with _agent_locks[principal.member["client_id"]], _project_locks[principal.project_id]:
        data, replayed = _idem(conn, principal, "c2", payload.get("idempotency_key"), run)
    return _ok(data, replayed)


@router.get("/commands/c3/iterations")
def c3_list(iteration_no: str | None = None, status: str | None = None,
            principal: Principal = Depends(current_principal),
            conn: sqlite3.Connection = Depends(get_db)):
    """C3 LIST：默认列出活跃迭代；可传 iteration_no 精确回查（含已发布/已中止），
    或 status=RELEASED 列出已发布迭代。发布字段在任何状态下都返回，缺失时用 null/空数组表达。"""
    _require_agent(principal)
    iteration_no = (iteration_no or "").strip() or None
    status = (status or "").strip().upper() or None
    if status is not None and status not in ITERATION_STATUS_LABELS:
        raise ApiError("INVALID_ITERATION_STATUS", "迭代状态筛选值不合法", 400,
                       {"allowed": list(ITERATION_STATUS_LABELS)})
    if iteration_no:
        where = "project_id = ? AND iteration_no = ?"
        params = [principal.project_id, iteration_no]
    elif status:
        where = "project_id = ? AND status = ?"
        params = [principal.project_id, status]
    else:
        marks = ",".join("?" for _ in OPEN_ITERATION_STATUSES)
        where = f"project_id = ? AND status IN ({marks})"
        params = [principal.project_id, *OPEN_ITERATION_STATUSES]
    rows = conn.execute(
        f"SELECT * FROM iterations WHERE {where} ORDER BY id DESC",
        params,
    ).fetchall()
    if iteration_no and not rows:
        raise ApiError("ITERATION_NOT_FOUND", f"迭代 {iteration_no} 不存在", 404,
                       {"iteration_no": iteration_no})
    running = conn.execute(
        "SELECT iteration_no FROM iterations WHERE project_id = ? AND status = 'IN_EXECUTION' "
        "ORDER BY id DESC LIMIT 1",
        (principal.project_id,),
    ).fetchone()
    items = []
    for row in rows:
        data = iteration_row(conn, row, with_items=False)
        data["status_label"] = ITERATION_STATUS_LABELS.get(row["status"], row["status"])
        data["takeable"] = (row["status"] == "APPROVED" and not running
                            and can_take(principal))
        data["is_executor"] = row["executor_member_id"] == principal.member_id
        items.append(data)
    if iteration_no:
        scope = f"迭代 {iteration_no}"
    elif status:
        scope = f"状态为「{ITERATION_STATUS_LABELS.get(status, status)}」的迭代"
    else:
        scope = "活跃迭代"
    brief = f"当前项目{scope} {len(items)} 个"
    if not status and not iteration_no:
        brief += ("；同一时间只允许一个执行中迭代"
                  + (f"，当前执行中：{running['iteration_no']}" if running else "，当前没有执行中迭代"))
    return _ok({"command": "C3", "command_name": "执行迭代", "action": "LIST",
                "filters": {"iteration_no": iteration_no, "status": status},
                "items": items, "brief": brief})


@router.post("/commands/c3/take")
async def c3_take(payload: dict, principal: Principal = Depends(current_principal),
                  conn: sqlite3.Connection = Depends(get_db)):
    _require_agent(principal)
    _require_agent_role(principal, ROLE_EXECUTOR)

    def run():
        iteration = _iteration_for_agent(conn, principal, str(payload.get("iteration_no") or ""))
        pack = iteration_service.take_iteration(conn, principal, iteration)
        return {"command": "C3", "command_name": "执行迭代", "action": "TAKE", "pack": pack}

    async with _agent_locks[principal.member["client_id"]], _project_locks[principal.project_id]:
        data, replayed = _idem(conn, principal, "c3_take", payload.get("idempotency_key"), run)
    conn.commit()
    return _ok(data, replayed)


@router.post("/commands/c3/pack")
async def c3_pack(payload: dict, principal: Principal = Depends(current_principal),
                  conn: sqlite3.Connection = Depends(get_db)):
    _require_agent(principal)

    def run():
        iteration = _iteration_for_agent(conn, principal, str(payload.get("iteration_no") or ""))
        # 先判迭代状态，再判执行主理：草案/待评审与已收口迭代给出各自的语义拒绝码。
        if iteration["status"] in ("DRAFT", "PENDING_REVIEW"):
            raise ApiError("ITERATION_NOT_APPROVED", "迭代尚未评审通过，不能获取任务包", 409,
                           {"status": iteration["status"]})
        if iteration["status"] in ("DEV_DONE", "RELEASED", "ABORTED"):
            raise ApiError("ITERATION_CLOSED", "迭代已研发完成、已发布或已中止，不能获取任务包", 409,
                           {"status": iteration["status"]})
        _assert_executor(principal, iteration)
        return {"command": "C3", "command_name": "执行迭代", "action": "PACK",
                "pack": iteration_service.task_pack(conn, iteration, payload.get("since"))}

    async with _agent_locks[principal.member["client_id"]], _project_locks[principal.project_id]:
        data, replayed = _idem(conn, principal, "c3_pack", payload.get("idempotency_key"), run)
    return _ok(data, replayed)


@router.post("/commands/c3/submit-report")
async def c3_submit_report(payload: dict, principal: Principal = Depends(current_principal),
                           conn: sqlite3.Connection = Depends(get_db)):
    """C3 SUBMIT_REPORT：执行侧提交完成报告草稿，不改状态，等待责任主理确认。"""
    _require_agent(principal)

    def run():
        iteration = _iteration_for_agent(conn, principal, str(payload.get("iteration_no") or ""))
        updated = iteration_service.submit_completion_report(conn, principal, iteration, payload)
        for entry in payload.get("images") or []:
            if isinstance(entry, dict):
                image_service.add_image(
                    conn, principal.project_id, "report", updated["iteration_no"],
                    str(entry.get("filename") or ""), str(entry.get("content_base64") or ""),
                    principal.member_id,
                )
        report = iteration_service.report_payload(conn, updated)
        return {"command": "C3", "command_name": "执行迭代", "action": "SUBMIT_REPORT",
                "iteration": iteration_row(conn, updated),
                "has_report": report["has_report"],
                "draft": report["draft"],
                "report_chars": report["chars"],
                "missing_sections": report["missing_sections"],
                "items_diff_summary": report["items_diff_summary"],
                "report_stale": report["stale"],
                "report_url": f"/api/iterations/{updated['iteration_no']}/report",
                "report_download_url": f"/api/iterations/{updated['iteration_no']}/report/raw",
                "next_step": ("由责任主理在界面确认或通过 C3 CONFIRM 确认研发完成；报告缺节、"
                              "遗漏逐条实现差异或条目在报告后发生变化时确认会被拒绝"),
                "memory_review": memory_service.build_completion_memory_review(conn, updated, "SUBMIT_REPORT"),
                "progress_overview": memory_service.overview_payload(conn, principal.project_id)}

    async with _agent_locks[principal.member["client_id"]], _project_locks[principal.project_id]:
        data, replayed = _idem(conn, principal, "c3_submit_report", payload.get("idempotency_key"), run)
    conn.commit()
    return _ok(data, replayed)


@router.post("/commands/c3/confirm")
async def c3_confirm(payload: dict, principal: Principal = Depends(current_principal),
                     conn: sqlite3.Connection = Depends(get_db)):
    _require_agent(principal)
    _require_agent_role(principal, ROLE_EXECUTOR)

    def run():
        iteration = _iteration_for_agent(conn, principal, str(payload.get("iteration_no") or ""))
        updated = iteration_service.confirm_completion(conn, principal, iteration, payload)
        data = iteration_row(conn, updated)
        return {"command": "C3", "command_name": "执行迭代", "action": "CONFIRM",
                "iteration": data, "completion": data["completion"],
                "memory_review": memory_service.build_completion_memory_review(conn, updated, "CONFIRM")}

    async with _agent_locks[principal.member["client_id"]], _project_locks[principal.project_id]:
        data, replayed = _idem(conn, principal, "c3_confirm", payload.get("idempotency_key"), run)
    conn.commit()
    return _ok(data, replayed)


@router.post("/commands/c3/release")
async def c3_release(payload: dict, principal: Principal = Depends(current_principal),
                     conn: sqlite3.Connection = Depends(get_db)):
    """C3 RELEASE：项目负责人所属 Agent 代其发布迭代，须显式确认证据。"""
    _require_agent(principal)
    _require_agent_role(principal, ROLE_ADMIN)

    def run():
        iteration = _iteration_for_agent(conn, principal, str(payload.get("iteration_no") or ""))
        updated = iteration_service.release_iteration(conn, principal, iteration, payload)
        data = iteration_row(conn, updated)
        return {"command": "C3", "command_name": "执行迭代", "action": "RELEASE",
                "iteration": data, "release": data["release"],
                "next_step": "迭代已闭环；若本轮尚未完成共享记忆评估，请用 C6 EVALUATE 留痕"}

    async with _agent_locks[principal.member["client_id"]], _project_locks[principal.project_id]:
        data, replayed = _idem(conn, principal, "c3_release", payload.get("idempotency_key"), run)
    conn.commit()
    return _ok(data, replayed)


@router.post("/commands/c3/update-release-note")
async def c3_update_release_note(payload: dict, principal: Principal = Depends(current_principal),
                                 conn: sqlite3.Connection = Depends(get_db)):
    """C3 UPDATE_RELEASE_NOTE：Agent 订正已发布迭代的更新说明，成功与失败均留审计。"""
    _require_agent(principal)
    iteration_no = str(payload.get("iteration_no") or "").strip()

    def run():
        iteration = _iteration_for_agent(conn, principal, iteration_no)
        updated = iteration_service.update_release_note(conn, principal, iteration, payload)
        data = iteration_row(conn, updated)
        return {"command": "C3", "command_name": "执行迭代", "action": "UPDATE_RELEASE_NOTE",
                "iteration": data, "release_note": data["release_note"],
                "next_step": "更新说明已订正；版本历史与审计可在迭代详情「更新说明」查看"}

    try:
        async with _agent_locks[principal.member["client_id"]], _project_locks[principal.project_id]:
            data, replayed = _idem(conn, principal, "c3_update_release_note",
                                   payload.get("idempotency_key"), run)
    except ApiError as exc:
        iteration_service.audit_release_note_failure(
            conn, principal, iteration_no, exc,
            reason=str(payload.get("reason") or "").strip() or None,
        )
        conn.commit()
        raise
    conn.commit()
    return _ok(data, replayed)


@router.post("/commands/c3/abort")
async def c3_abort(payload: dict, principal: Principal = Depends(current_principal),
                   conn: sqlite3.Connection = Depends(get_db)):
    """C3 ABORT：项目负责人所属 Agent 代其中止非终态迭代，须开关开启并带明确授权原话。"""
    _require_agent(principal)

    def run():
        iteration = _iteration_for_agent(conn, principal, str(payload.get("iteration_no") or ""))
        updated = iteration_service.agent_abort_iteration(conn, principal, iteration, payload)
        data = iteration_row(conn, updated)
        return {"command": "C3", "command_name": "执行迭代", "action": "ABORT",
                "iteration": data, "abort": data["abort"]}

    async with _agent_locks[principal.member["client_id"]], _project_locks[principal.project_id]:
        data, replayed = _idem(conn, principal, "c3_abort", payload.get("idempotency_key"), run)
    conn.commit()
    return _ok(data, replayed)


@router.post("/commands/c3/review")
async def c3_review(payload: dict, principal: Principal = Depends(current_principal),
                    conn: sqlite3.Connection = Depends(get_db)):
    """C3 REVIEW：评审人所属自然人的 Agent 代提交评审结论，须显式确认证据。"""
    _require_agent(principal)
    _require_agent_role(principal, ROLE_REVIEWER, ROLE_ADMIN)

    def run():
        iteration = _iteration_for_agent(conn, principal, str(payload.get("iteration_no") or ""))
        updated = iteration_service.review_iteration(
            conn, principal, iteration,
            str(payload.get("decision") or ""),
            payload.get("comment") or "",
            payload.get("reject_type"),
            proxy_confirmed=payload.get("proxy_confirmed") is True,
            proxy_confirmation_note=payload.get("proxy_confirmation_note"),
        )
        data = iteration_row(conn, updated)
        return {"command": "C3", "command_name": "执行迭代", "action": "REVIEW",
                "iteration": data, "review": data["review"]}

    async with _agent_locks[principal.member["client_id"]], _project_locks[principal.project_id]:
        data, replayed = _idem(conn, principal, "c3_review", payload.get("idempotency_key"), run)
    conn.commit()
    return _ok(data, replayed)


@router.post("/commands/c3/submit-review")
async def c3_submit_review(payload: dict, principal: Principal = Depends(current_principal),
                           conn: sqlite3.Connection = Depends(get_db)):
    """C3 SUBMIT_REVIEW：把草案提交评审，由具备评审权限的成员评审。"""
    _require_agent(principal)

    def run():
        iteration = _iteration_for_agent(conn, principal, str(payload.get("iteration_no") or ""))
        updated = iteration_service.submit_review(conn, principal, iteration)
        return {"command": "C3", "command_name": "执行迭代", "action": "SUBMIT_REVIEW",
                "iteration": iteration_row(conn, updated)}

    async with _agent_locks[principal.member["client_id"]], _project_locks[principal.project_id]:
        data, replayed = _idem(conn, principal, "c3_submit_review", payload.get("idempotency_key"), run)
    conn.commit()
    return _ok(data, replayed)


@router.post("/commands/c3/add-items")
async def c3_add_items(payload: dict, principal: Principal = Depends(current_principal),
                       conn: sqlite3.Connection = Depends(get_db)):
    """C3 ADD_ITEMS：草案、待评审或执行中（确认完成前）把池内待处理条目加入迭代。"""
    _require_agent(principal)

    def run():
        iteration = _iteration_for_agent(conn, principal, str(payload.get("iteration_no") or ""))
        updated = iteration_service.add_items_to_iteration(
            conn, principal, iteration, payload.get("item_nos") or []
        )
        return {"command": "C3", "command_name": "执行迭代", "action": "ADD_ITEMS",
                "iteration": iteration_row(conn, updated)}

    async with _agent_locks[principal.member["client_id"]], _project_locks[principal.project_id]:
        data, replayed = _idem(conn, principal, "c3_add_items", payload.get("idempotency_key"), run)
    conn.commit()
    return _ok(data, replayed)


@router.post("/commands/c4")
async def c4(payload: dict, principal: Principal = Depends(current_principal),
             conn: sqlite3.Connection = Depends(get_db)):
    _require_agent(principal)
    _require_agent_role(principal, ROLE_EXECUTOR)

    def run():
        iteration = _iteration_for_agent(conn, principal, str(payload.get("iteration_no") or ""))
        item_payload = dict(payload)
        item_payload["agent_summary"] = payload.get("conversation_summary")
        item_payload["agent_only"] = True
        # add_iteration_item 先判迭代状态（DRAFT/PENDING_REVIEW/APPROVED 等非执行中 → ITERATION_CLOSED），
        # 再判执行主理，避免状态不符时先返回 NOT_ITERATION_OWNER。
        item = iteration_service.add_iteration_item(conn, principal, iteration, item_payload)
        for entry in payload.get("images") or []:
            if isinstance(entry, dict):
                image_service.add_image(
                    conn, principal.project_id, "work_item", item["item_no"],
                    str(entry.get("filename") or ""), str(entry.get("content_base64") or ""),
                    principal.member_id,
                )
        image_service.attach_content_attachments(
            conn, principal.project_id, "work_item", item["item_no"],
            [item["description"] or "", item["acceptance"] or ""],
            actor_member_id=principal.member_id,
            explicit_ids=_attachment_ids(payload),
        )
        data = work_item_row(conn, item)
        return {"command": "C4", "command_name": "迭代条目登记", "iteration_no": iteration["iteration_no"],
                "item": data, "owner": iteration["executor_owner_member_id"] and
                {"member_id": iteration["executor_owner_member_id"]}}

    async with _agent_locks[principal.member["client_id"]], _project_locks[principal.project_id]:
        data, replayed = _idem(conn, principal, "c4", payload.get("idempotency_key"), run)
    conn.commit()
    return _ok(data, replayed)


@router.post("/commands/c5")
async def c5(payload: dict, principal: Principal = Depends(current_principal),
             conn: sqlite3.Connection = Depends(get_db)):
    _require_agent(principal)
    _require_agent_role(principal, ROLE_EXECUTOR)

    def run():
        iteration = _iteration_for_agent(conn, principal, str(payload.get("iteration_no") or ""))
        result = iteration_service.update_progress(
            conn, principal, iteration,
            payload.get("progress") or "",
            payload.get("expected_updated_at"),
            executor_only=True,
        )
        return {"command": "C5", "command_name": "更新进展说明", **result}

    async with _agent_locks[principal.member["client_id"]], _project_locks[principal.project_id]:
        data, replayed = _idem(conn, principal, "c5", payload.get("idempotency_key"), run)
    conn.commit()
    return _ok(data, replayed)


@router.post("/commands/c6")
async def c6(payload: dict, principal: Principal = Depends(current_principal),
             conn: sqlite3.Connection = Depends(get_db)):
    """C6 项目记忆：LIST 查询 / PROPOSE 提案 / EVALUATE 完成评估 / CONFIRM 代所属自然人确认。"""
    _require_agent(principal)
    action = str(payload.get("action") or "PROPOSE").upper()
    if action == "LIST":
        kind = str(payload.get("kind") or "").strip() or None
        status = str(payload.get("status") or "").strip() or None
        result = memory_service.list_memories(conn, principal.project_id, kind, status, 1, 100)
        return _ok({"command": "C6", "command_name": "项目记忆", "action": "LIST",
                    "memories": result["items"], "counts": result["counts"],
                    "pending_count": result["pending_count"], "total": result["total"],
                    "has_more": result["has_more"]})
    if action == "GET_INTRO":
        return _ok({"command": "C6", "command_name": "项目记忆", "action": "GET_INTRO",
                    **memory_service.intro_payload(conn, principal.project_id)})
    _reject_read_only_agent(principal)

    if action == "PROPOSE":
        def run():
            result = memory_service.propose(conn, principal, payload)
            return {"command": "C6", "command_name": "项目记忆", "action": "PROPOSE", **result}
    elif action == "EVALUATE":
        def run():
            iteration_no = str(payload.get("iteration_no") or "").strip()
            if not iteration_no:
                raise ApiError("ITERATION_REQUIRED", "记忆评估须指明迭代编号", 400)
            iteration = _iteration_for_agent(conn, principal, iteration_no)
            summary = memory_service.record_iteration_review(
                conn, principal, iteration,
                str(payload.get("decision") or ""),
                str(payload.get("reason") or ""),
                payload.get("memory_nos") or [],
            )
            return {"command": "C6", "command_name": "项目记忆", "action": "EVALUATE",
                    "iteration_no": iteration_no, "memory_review": summary,
                    "detail": memory_service.build_completion_memory_review(conn, iteration, "EVALUATE")}
    elif action == "CONFIRM":
        def run():
            memory_no = str(payload.get("memory_no") or "").strip()
            if not memory_no:
                raise ApiError("MEMORY_NO_REQUIRED", "代确认须指明记忆编号", 400)
            memory = memory_service.get_memory(conn, principal.project_id, memory_no)
            result = memory_service.confirm_via_agent(conn, principal, memory, payload)
            return {"command": "C6", "command_name": "项目记忆", "action": "CONFIRM", **result}
    elif action == "SET_INTRO":
        def run():
            result = memory_service.set_project_intro(
                conn, principal, payload.get("content"), payload.get("note"))
            return {"command": "C6", "command_name": "项目记忆", "action": "SET_INTRO", **result}
    else:
        raise ApiError("INVALID_ACTION",
                       "C6 只支持 LIST / PROPOSE / EVALUATE / CONFIRM / GET_INTRO / SET_INTRO", 400,
                       {"allowed": ["LIST", "PROPOSE", "EVALUATE", "CONFIRM", "GET_INTRO", "SET_INTRO"]})

    async with _agent_locks[principal.member["client_id"]], _project_locks[principal.project_id]:
        data, replayed = _idem(conn, principal, f"c6_{action.lower()}", payload.get("idempotency_key"), run)
    return _ok(data, replayed)


@router.get("/commands/c8/feedback")
def c8(feedback_no: str | None = None, status: str | None = None, q: str | None = None,
       progress: str | None = None, page: int = 1, page_size: int = 20,
       principal: Principal = Depends(current_principal),
       conn: sqlite3.Connection = Depends(get_db)):
    """C8 反馈清单查询：无编号时返回筛选后的列表，带编号时返回单条详情。"""
    _require_agent(principal)
    if feedback_no:
        row = get_feedback(conn, principal.project_id, str(feedback_no))
        data = feedback_row(conn, row, with_progress=True)
        label = FEEDBACK_STATUS_LABELS.get(row["status"], row["status"])
        data["command"] = "C8"
        data["command_name"] = "反馈清单查询"
        data["brief"] = (
            f"{row['feedback_no']}「{row['title']}」当前状态「{label}」，"
            f"来源「{SOURCE_LABELS.get(row['source'], row['source'])}」，提交于 {_stamp(row['created_at'])}"
            f"{'，已转正为 ' + row['promoted_to'] if row['promoted_to'] else ''}。"
        )
        return _ok(data)

    code = _resolve_choice(status, FEEDBACK_STATUS_LABELS, "INVALID_STATUS", "反馈状态")
    progress_code = _resolve_choice(progress, DELIVERY_PROGRESS_LABELS,
                                    "INVALID_DELIVERY_PROGRESS", "交付进度")
    page_no, size = _paging(page, page_size)
    clauses = ["project_id = ?"]
    args: list = [principal.project_id]
    if code:
        clauses.append("status = ?")
        args.append(code)
    term = str(q or "").strip()
    if term:
        clauses.append("(title LIKE ? OR description LIKE ? OR feedback_no LIKE ?)")
        args.extend([_like(term)] * 3)
    where = " AND ".join(clauses)
    if progress_code:
        # 交付进度与详情页共用 feedback_downstream 汇总，不另写 SQL 判定。
        candidates = conn.execute(
            f"SELECT * FROM feedbacks WHERE {where} ORDER BY id DESC", args).fetchall()
        filtered = []
        for row in candidates:
            payload = feedback_row(conn, row, with_progress=True)
            if payload["downstream"]["delivery_status"] == progress_code:
                filtered.append((row, payload["downstream"]))
        total = len(filtered)
        page_rows = filtered[(page_no - 1) * size: page_no * size]
    else:
        total = conn.execute(
            f"SELECT COUNT(*) AS n FROM feedbacks WHERE {where}", args).fetchone()["n"]
        rows = conn.execute(
            f"SELECT * FROM feedbacks WHERE {where} ORDER BY id DESC LIMIT ? OFFSET ?",
            (*args, size, (page_no - 1) * size),
        ).fetchall()
        page_rows = [(row, feedback_row(conn, row, with_progress=True)["downstream"])
                     for row in rows]
    counts = {row["status"]: row["n"] for row in conn.execute(
        "SELECT status, COUNT(*) AS n FROM feedbacks WHERE project_id = ? GROUP BY status",
        (principal.project_id,),
    ).fetchall()}
    items = [{
        "feedback_no": row["feedback_no"],
        "title": row["title"],
        "status": row["status"],
        "status_label": FEEDBACK_STATUS_LABELS.get(row["status"], row["status"]),
        "source": row["source"],
        "source_label": SOURCE_LABELS.get(row["source"], row["source"]),
        "created_at": row["created_at"],
        "delivery_status": downstream["delivery_status"],
        "delivery_label": downstream["delivery_label"],
        "downstream_summary": downstream["summary"],
        "one_line": (
            f"{row['feedback_no']}｜{FEEDBACK_STATUS_LABELS.get(row['status'], row['status'])}｜"
            f"{downstream['delivery_label']}｜{row['title']}｜{_stamp(row['created_at'])}"
        ),
    } for row, downstream in page_rows]
    pending = counts.get("RECEIVED", 0) + counts.get("TRIAGING", 0)
    return _ok({
        "command": "C8", "command_name": "反馈清单查询",
        "filters": {"status": code, "q": term or None, "progress": progress_code},
        "progress_options": [{"value": key, "label": DELIVERY_PROGRESS_LABELS[key]}
                             for key in DELIVERY_PROGRESS_ORDER],
        "page": page_no, "page_size": size, "total": total, "has_more": page_no * size < total,
        "counts": counts, "items": items,
        "brief": (f"当前项目共 {sum(counts.values())} 条反馈，待评估 {pending} 条；"
                  f"本次筛选 {total} 条，返回第 {page_no} 页 {len(items)} 条。"),
    })


@router.get("/commands/c9/workitems")
def c9(item_no: str | None = None, type: str | None = None, status: str | None = None,
        q: str | None = None, iteration_no: str | None = None,
        page: int = 1, page_size: int = 20, principal: Principal = Depends(current_principal),
        conn: sqlite3.Connection = Depends(get_db)):
    """C9 需求/BUG 清单查询：无编号时返回筛选后的列表，带编号时返回单条详情。"""
    _require_agent(principal)
    if item_no:
        row = get_work_item(conn, principal.project_id, str(item_no))
        data = work_item_row(conn, row)
        data["command"] = "C9"
        data["command_name"] = "需求/BUG 清单查询"
        placed = f"已排入 {data['iteration_no']}" if data["iteration_no"] else "尚未排入迭代"
        data["brief"] = (
            f"{data['item_no']}（{data['type_label']}）「{data['title']}」当前状态「{data['status_label']}」，"
            f"优先级 {data['priority']}，{placed}，提交于 {_stamp(data['created_at'])}。"
        )
        return _ok(data)

    item_type = _resolve_choice(type, ITEM_TYPE_LABELS, "INVALID_ITEM_TYPE", "条目类型")
    code = _resolve_choice(status, ITEM_STATUS_LABELS, "INVALID_STATUS", "条目状态")
    page_no, size = _paging(page, page_size)
    clauses = ["w.project_id = ?"]
    args: list = [principal.project_id]
    if item_type:
        clauses.append("w.type = ?")
        args.append(item_type)
    if code:
        clauses.append("w.status = ?")
        args.append(code)
    term = str(q or "").strip()
    if term:
        clauses.append("(w.title LIKE ? OR w.description LIKE ? OR w.item_no LIKE ?)")
        args.extend([_like(term)] * 3)
    iteration = None
    if str(iteration_no or "").strip():
        iteration = conn.execute(
            "SELECT id, iteration_no FROM iterations WHERE project_id = ? AND iteration_no = ?",
            (principal.project_id, str(iteration_no).strip()),
        ).fetchone()
        if not iteration:
            raise ApiError("ITERATION_NOT_FOUND", f"迭代 {iteration_no} 不存在", 404,
                           {"iteration_no": iteration_no})
        clauses.append("w.iteration_id = ?")
        args.append(iteration["id"])
    where = " AND ".join(clauses)
    total = conn.execute(f"SELECT COUNT(*) AS n FROM work_items w WHERE {where}", args).fetchone()["n"]
    rows = conn.execute(
        "SELECT w.item_no, w.type, w.title, w.status, w.importance, w.urgency, w.created_at, "
        f"i.iteration_no FROM work_items w LEFT JOIN iterations i ON i.id = w.iteration_id WHERE {where} "
        "ORDER BY CASE w.status WHEN 'PENDING' THEN 0 WHEN 'SCHEDULED' THEN 1 "
        "WHEN 'DONE' THEN 2 ELSE 3 END, w.id DESC LIMIT ? OFFSET ?",
        (*args, size, (page_no - 1) * size),
    ).fetchall()
    counts = {row["status"]: row["n"] for row in conn.execute(
        "SELECT status, COUNT(*) AS n FROM work_items WHERE project_id = ? GROUP BY status",
        (principal.project_id,),
    ).fetchall()}
    type_counts = {row["type"]: row["n"] for row in conn.execute(
        "SELECT type, COUNT(*) AS n FROM work_items WHERE project_id = ? GROUP BY type",
        (principal.project_id,),
    ).fetchall()}
    items = [{
        "item_no": row["item_no"],
        "type": row["type"],
        "type_label": ITEM_TYPE_LABELS.get(row["type"], row["type"]),
        "title": row["title"],
        "status": row["status"],
        "status_label": ITEM_STATUS_LABELS.get(row["status"], row["status"]),
        "iteration_no": row["iteration_no"],
        "created_at": row["created_at"],
        "one_line": (
            f"{row['item_no']}｜{ITEM_TYPE_LABELS.get(row['type'], row['type'])}｜"
            f"{ITEM_STATUS_LABELS.get(row['status'], row['status'])}｜{row['title']}｜"
            f"{_stamp(row['created_at'])}"
        ),
    } for row in rows]
    return _ok({
        "command": "C9", "command_name": "需求/BUG 清单查询",
        "filters": {"type": item_type, "status": code, "q": term or None,
                    "iteration_no": iteration["iteration_no"] if iteration else None},
        "page": page_no, "page_size": size, "total": total, "has_more": page_no * size < total,
        "counts": counts, "type_counts": type_counts, "items": items,
        "brief": (f"当前项目共 {sum(counts.values())} 条需求/BUG（需求 {type_counts.get('REQ', 0)}、"
                  f"缺陷 {type_counts.get('BUG', 0)}），待处理 {counts.get('PENDING', 0)} 条；"
                  f"本次筛选 {total} 条，返回第 {page_no} 页 {len(items)} 条。"),
    })


@router.post("/commands/c10/feedback")
async def c10(payload: dict, principal: Principal = Depends(current_principal),
              conn: sqlite3.Connection = Depends(get_db)):
    _require_agent(principal)
    # 反馈提交不受功能角色限制：有效成员 Agent 即可，无需为 Agent 分配功能角色。

    def run():
        row, owner = pools.agent_submit_feedback(conn, principal.project, principal, payload)
        for entry in payload.get("images") or []:
            if isinstance(entry, dict):
                image_service.add_image(
                    conn, principal.project_id, "feedback", row["feedback_no"],
                    str(entry.get("filename") or ""), str(entry.get("content_base64") or ""),
                    principal.member_id,
                )
        image_service.attach_content_attachments(
            conn, principal.project_id, "feedback", row["feedback_no"],
            [row["description"] or ""],
            actor_member_id=principal.member_id,
            explicit_ids=_attachment_ids(payload),
        )
        label = FEEDBACK_STATUS_LABELS.get(row["status"], row["status"])
        return {
            "command": "C10", "command_name": "反馈代提交",
            "feedback_no": row["feedback_no"], "title": row["title"],
            "status": row["status"], "status_label": label,
            "source": row["source"], "source_label": SOURCE_LABELS.get(row["source"], row["source"]),
            "images": image_service.images_for(conn, principal.project_id, "feedback", row["feedback_no"]),
            "agent": {"member_id": principal.member_id, "name": principal.display_name},
            "owner": owner,
            "next_step": "已进入问题反馈池，等待需求管理员评估；判断值得做后会转成需求或 BUG。",
            "brief": f"已替你提交反馈 {row['feedback_no']}「{row['title']}」，当前状态「{label}」。",
        }

    async with _agent_locks[principal.member["client_id"]], _project_locks[principal.project_id]:
        data, replayed = _idem(conn, principal, "c10", payload.get("idempotency_key"), run)
    return _ok(data, replayed)


@router.post("/commands/c11/workitems")
async def c11(payload: dict, principal: Principal = Depends(current_principal),
              conn: sqlite3.Connection = Depends(get_db)):
    _require_agent(principal)
    # 需求/BUG 提交要求 Agent 自身与所属自然人均具备功能角色（含提交者），人机权限取交集。
    if not has_functional_role(principal.roles):
        raise ApiError(
            "FORBIDDEN",
            "项目成员无功能角色，仅可查看；如需提交需求/BUG，请联系项目负责人分配功能角色（含提交者）",
            403,
            {"required_role": "功能角色（含提交者）"},
        )

    def run():
        item, owner = pools.agent_submit_work_item(conn, principal.project, principal, payload)
        for entry in payload.get("images") or []:
            if isinstance(entry, dict):
                image_service.add_image(
                    conn, principal.project_id, "work_item", item["item_no"],
                    str(entry.get("filename") or ""), str(entry.get("content_base64") or ""),
                    principal.member_id,
                )
        image_service.attach_content_attachments(
            conn, principal.project_id, "work_item", item["item_no"],
            [item["description"] or "", item["acceptance"] or ""],
            actor_member_id=principal.member_id,
            explicit_ids=_attachment_ids(payload),
        )
        data = work_item_row(conn, item)
        return {
            "command": "C11", "command_name": "需求/BUG 代提交",
            "item_no": item["item_no"], "type": item["type"], "type_label": data["type_label"],
            "title": item["title"], "status": item["status"], "status_label": data["status_label"],
            "priority": data["priority"], "quadrant_label": data["quadrant_label"],
            "source": item["source"], "source_label": data["source_label"],
            "images": data["images"],
            "agent": {"member_id": principal.member_id, "name": principal.display_name},
            "owner": owner,
            "next_step": "已进入需求/BUG 池，等待评估与排入迭代。",
            "brief": (f"已替你登记{data['type_label']} {item['item_no']}「{item['title']}」，"
                      f"当前状态「{data['status_label']}」。"),
        }

    async with _agent_locks[principal.member["client_id"]], _project_locks[principal.project_id]:
        data, replayed = _idem(conn, principal, "c11", payload.get("idempotency_key"), run)
    return _ok(data, replayed)


@router.post("/commands/c12")
async def c12(payload: dict, principal: Principal = Depends(current_principal),
              conn: sqlite3.Connection = Depends(get_db)):
    """C12 修改能力：代自然人修改需求/BUG/反馈内容与属性，按白名单字段生成版本并留痕。"""
    _require_agent(principal)
    _reject_read_only_agent(principal)

    def run():
        kind = str(payload.get("kind") or payload.get("target") or "").strip().upper()
        if kind in ("需求", "缺陷"):
            kind = "REQ" if kind == "需求" else "BUG"
        if kind not in ("REQ", "BUG", "FEEDBACK"):
            raise ApiError("INVALID_KIND", "kind 只能是 REQ / BUG / FEEDBACK", 400,
                           {"allowed": ["REQ", "BUG", "FEEDBACK"]})
        target_no = str(payload.get("target_no") or payload.get("item_no") or payload.get("feedback_no") or "").strip()
        if not target_no:
            raise ApiError("MISSING_FIELDS", "必须提供 target_no", 400, {"missing": ["target_no"]})
        changes = payload.get("changes")
        if not isinstance(changes, dict) or not changes:
            raise ApiError("MISSING_FIELDS", "changes 不能为空", 400, {"missing": ["changes"]})
        target_type = version_service.TARGET_FEEDBACK if kind == "FEEDBACK" else version_service.TARGET_WORK_ITEM
        row = version_service.load_target(conn, principal.project_id, target_type, target_no)
        if kind != "FEEDBACK" and row["type"] != kind:
            raise ApiError("ITEM_NOT_FOUND", f"{target_no} 不是 {kind} 类型条目", 404,
                           {"target_no": target_no, "actual_type": row["type"]})
        if not version_service.can_edit(conn, principal, target_type, row):
            raise ApiError("FORBIDDEN", "只能修改自己创建的内容；管理角色可修改本项目全部内容", 403,
                           {"target_no": target_no})
        row, version_no, changed = version_service.apply_update(
            conn, principal, target_type, row, changes, note="C12 代改")
        owner = None
        if principal.owner_member_id:
            owner_row = conn.execute("SELECT id, name FROM members WHERE id = ?",
                                     (principal.owner_member_id,)).fetchone()
            if owner_row:
                owner = {"member_id": int(owner_row["id"]), "name": owner_row["name"]}
        return {
            "command": "C12", "command_name": "修改条目内容",
            "kind": kind, "target_no": target_no, "version_no": version_no,
            "changed_fields": changed,
            "content": version_service.snapshot_of(row, target_type),
            "agent": {"member_id": principal.member_id, "name": principal.display_name},
            "owner": owner,
            "brief": f"已代为修改 {target_no} 的 {len(changed)} 个字段，生成版本 v{version_no}。",
        }

    async with _agent_locks[principal.member["client_id"]], _project_locks[principal.project_id]:
        data, replayed = _idem(conn, principal, "c12", payload.get("idempotency_key"), run)
    conn.commit()
    return _ok(data, replayed)


_C7_TOPICS = {
    "接入": ("onboarding", ()),
    "onboarding": ("onboarding", ()),
    "命令": ("commands", ()),
    "commands": ("commands", ()),
    "流程": ("usage", ("一轮迭代从头到尾怎么走", "最小闭环")),
    "flows": ("usage", ("一轮迭代从头到尾怎么走", "最小闭环")),
    "排查": ("troubleshooting", ()),
    "troubleshooting": ("troubleshooting", ()),
}
_C7_TOPIC_NAMES = ("接入", "命令", "流程", "排查")


@router.get("/commands/c7")
def c7(topic: str | None = None, principal: Principal = Depends(current_principal),
       conn: sqlite3.Connection = Depends(get_db)):
    """C7 使用教程：只读返回教程内容，并回显身份与环境，兼作接入连通性验证。"""
    _require_agent(principal)
    raw = str(topic or "").strip()
    key = raw.lower() if raw.isascii() else raw
    if raw and key not in _C7_TOPICS:
        raise ApiError("INVALID_TOPIC", "主题只能是 接入 / 命令 / 流程 / 排查", 400,
                       {"allowed_topics": list(_C7_TOPIC_NAMES)})
    doc_id, keywords = _C7_TOPICS.get(key, ("usage", ()))
    page = agent_docs.doc_page(doc_id, with_markdown=False)
    owner = None
    if principal.owner_member_id:
        row = conn.execute("SELECT id, name FROM members WHERE id = ?",
                           (principal.owner_member_id,)).fetchone()
        if row:
            owner = {"member_id": int(row["id"]), "name": row["name"]}
    return _ok({
        "command": "C7",
        "command_name": "使用教程",
        "topic": raw or "all",
        "topics": list(_C7_TOPIC_NAMES),
        "tutorial": {
            "version": AGENT_DOC_VERSION,
            "title": page["title"],
            "markdown": agent_docs.select_sections(agent_docs.render_doc(doc_id), keywords),
            "filename": page["filename"],
            "download_path": page["download_path"],
        },
        "identity": {
            "kind": "agent",
            "agent": {
                "member_id": principal.member_id,
                "client_id": principal.member["client_id"],
                "name": principal.display_name,
            },
            "owner": owner,
            "roles": principal.roles,
            "effective_roles": principal.effective_roles,
        },
        "environment": {
            "server_version": APP_VERSION,
            "project": {
                "project_key": principal.project["project_key"],
                "name": principal.project["name"],
                "status": principal.project["status"],
            },
            "available_tools": AGENT_TOOL_COUNT,
            "doc_version": AGENT_DOC_VERSION,
        },
    })


@router.get("/commands/c13/notifications")
def c13(before_id: int | None = None, limit: int = 20,
        principal: Principal = Depends(current_principal),
        conn: sqlite3.Connection = Depends(get_db)):
    """C13 通知查询：只读本人未读通知，返回的条目在同一事务内自动标为已读。"""
    _require_agent(principal)
    size = max(1, min(50, int(limit or 20)))
    clauses = ["project_id = ?", "member_id = ?", "read_at IS NULL"]
    params: list = [principal.project_id, principal.member_id]
    if before_id:
        clauses.append("id < ?")
        params.append(int(before_id))
    where = " AND ".join(clauses)
    unread_before = conn.execute(
        f"SELECT COUNT(*) AS n FROM notifications WHERE {where}", params
    ).fetchone()["n"]
    rows = conn.execute(
        f"SELECT * FROM notifications WHERE {where} ORDER BY id DESC LIMIT ?",
        (*params, size + 1),
    ).fetchall()
    has_more = len(rows) > size
    rows = rows[:size]
    now = utcnow()
    if rows:
        marks = ",".join("?" * len(rows))
        conn.execute(
            f"UPDATE notifications SET read_at = ? WHERE id IN ({marks})",
            (now, *[int(r["id"]) for r in rows]),
        )
        audit(conn, principal.project_id, principal.member_id, "notification_agent_read", "notification",
              str(principal.member_id), None,
              {"agent": principal.display_name, "owner_member_id": principal.owner_member_id,
               "count": len(rows), "first_id": int(rows[0]["id"]), "last_id": int(rows[-1]["id"]),
               "at": now})
    unread_after = int(unread_before) - len(rows)
    conn.commit()
    return _ok({
        "command": "C13", "command_name": "通知查询",
        "items": [
            {
                "id": r["id"], "type": r["type"], "message": r["message"],
                "object_type": r["object_type"], "object_id": r["object_id"],
                "created_at": r["created_at"],
            }
            for r in rows
        ],
        "count": len(rows),
        "unread_count": max(0, unread_after),
        "has_more": has_more,
        "next_before_id": rows[-1]["id"] if rows and has_more else None,
        "brief": (f"本次返回 {len(rows)} 条未读通知，已自动标为已读；"
                  f"仍有 {max(0, unread_after)} 条未读{'，可用 before_id 继续翻页' if has_more else ''}。"),
    })


@router.get("/commands/c14/design-check")
def c14(iteration_no: str | None = None, detail_level: str | None = None,
        principal: Principal = Depends(current_principal),
        conn: sqlite3.Connection = Depends(get_db)):
    """C14 迭代条目设计信息完备度检查：只读，不修改条目、不写审计。"""
    _require_agent(principal)
    iteration_no = str(iteration_no or "").strip()
    if not iteration_no:
        raise ApiError("MISSING_FIELDS", "必须提供 iteration_no", 400, {"missing": ["iteration_no"]})
    iteration = _iteration_for_agent(conn, principal, iteration_no)
    data = design_check.check_iteration(conn, iteration, detail_level or "DETAIL")
    data["command"] = "C14"
    data["command_name"] = "迭代条目设计信息完备度检查"
    return _ok(data)


@router.post("/commands/c15/goal")
async def c15(payload: dict, principal: Principal = Depends(current_principal),
              conn: sqlite3.Connection = Depends(get_db)):
    """C15 修改迭代目标描述：与人工侧语义一致，按状态收敛权限并保留版本。"""
    _require_agent(principal)

    def run():
        iteration = _iteration_for_agent(conn, principal, str(payload.get("iteration_no") or ""))
        result = iteration_service.update_goal_period(
            conn, principal, iteration, payload.get("goal_period") or "", source="AGENT"
        )
        return {"command": "C15", "command_name": "修改迭代目标描述", **result}

    async with _agent_locks[principal.member["client_id"]], _project_locks[principal.project_id]:
        data, replayed = _idem(conn, principal, "c15", payload.get("idempotency_key"), run)
    conn.commit()
    return _ok(data, replayed)


@router.post("/commands/c16")
async def c16(payload: dict, principal: Principal = Depends(current_principal),
              conn: sqlite3.Connection = Depends(get_db)):
    """C16 反馈转正：Agent 代所属自然人把反馈转为需求/BUG，语义与人工转正一致。

    项目级开关 allow_agent_feedback_promote 默认关闭；关闭时明确拒绝，仍由自然人在页面转正。
    权限口径与人工转正一致：项目负责人或需求管理员；Agent 角色与所属自然人角色取交集。
    """
    _require_agent(principal)
    _require_agent_role(principal, ROLE_REQUIREMENT_ADMIN, ROLE_ADMIN)

    def run():
        if not principal.project["allow_agent_feedback_promote"]:
            raise ApiError(
                "AGENT_FEEDBACK_PROMOTE_DISABLED",
                "本项目未允许 Agent 自主转正反馈，请由具备转正权限的自然人在页面操作",
                403,
                {"setting": "allow_agent_feedback_promote"},
            )
        feedback_no = str(payload.get("feedback_no") or "").strip()
        if not feedback_no:
            raise ApiError("MISSING_FIELDS", "必须提供 feedback_no", 400, {"missing": ["feedback_no"]})
        feedback = get_feedback(conn, principal.project_id, feedback_no)
        identity = {"channel": "MCP", "subject_type": "AGENT",
                    "subject_owner_member_id": principal.owner_member_id}
        item = pools.promote_feedback(conn, principal, feedback, payload, identity=identity)
        feedback = get_feedback(conn, principal.project_id, feedback_no)
        return {
            "command": "C16", "command_name": "反馈转正",
            "feedback": feedback_row(conn, feedback),
            "work_item": work_item_row(conn, item),
            "agent": {"member_id": principal.member_id, "name": principal.display_name},
            "owner": ({"member_id": principal.owner_member_id,
                       "name": (conn.execute("SELECT name FROM members WHERE id = ?",
                                             (principal.owner_member_id,)).fetchone() or {"name": None})["name"]}
                      if principal.owner_member_id else None),
            "brief": f"已把反馈 {feedback_no} 转正为 {item['item_no']}。",
        }

    async with _agent_locks[principal.member["client_id"]], _project_locks[principal.project_id]:
        data, replayed = _idem(conn, principal, "c16", payload.get("idempotency_key"), run)
    conn.commit()
    return _ok(data, replayed)


@router.post("/commands/c17")
async def c17(payload: dict, principal: Principal = Depends(current_principal),
              conn: sqlite3.Connection = Depends(get_db)):
    """C17 条目生命周期：action=CLOSE 关闭条目或反馈、REOPEN 重开、MERGE 合并并迁移关联数据。"""
    _require_agent(principal)
    _require_agent_role(principal, ROLE_REQUIREMENT_ADMIN, ROLE_ADMIN)
    action = str(payload.get("action") or "").strip().upper()
    if action not in ("CLOSE", "REOPEN", "MERGE"):
        raise ApiError("INVALID_ACTION", "action 只能是 CLOSE / REOPEN / MERGE", 400,
                       {"allowed": ["CLOSE", "REOPEN", "MERGE"]})

    def run():
        item_no = str(payload.get("item_no") or "").strip()
        target_no = ""
        checks = [("item_no", item_no)]
        if action == "MERGE":
            target_no = str(payload.get("target_no") or payload.get("merged_into") or "").strip()
            checks.append(("target_no", target_no))
        missing = [name for name, value in checks if not value]
        if missing:
            raise ApiError("MISSING_FIELDS",
                           "必须提供 item_no 与 target_no" if action == "MERGE" else "必须提供 item_no",
                           400, {"missing": missing})
        if item_no.upper().startswith("FB-"):
            # 反馈编号走结案入口：角色口径与条目一致，Agent 另需项目开关与所属自然人明确确认。
            if action != "CLOSE":
                raise ApiError("INVALID_TARGET", "反馈编号只支持 action=CLOSE 结案", 400,
                               {"item_no": item_no})
            feedback = get_feedback(conn, principal.project_id, item_no)
            reason = str(payload.get("reason") or "").strip()
            if not reason:
                raise ApiError("MISSING_FIELDS", "反馈结案必须提供 reason", 400,
                               {"missing": ["reason"], "allowed": CLOSE_REASONS})
            feedback = pools.close_feedback(conn, principal, feedback, reason, payload)
            return {"command": "C17", "command_name": "条目生命周期", "action": action,
                    "target_type": "feedback", "mode": "AGENT_PROXY",
                    "feedback": feedback_row(conn, feedback),
                    "agent": {"member_id": principal.member_id, "name": principal.display_name},
                    "owner": ({"member_id": principal.owner_member_id,
                               "name": (conn.execute("SELECT name FROM members WHERE id = ?",
                                                     (principal.owner_member_id,)).fetchone()
                                        or {"name": None})["name"]}
                              if principal.owner_member_id else None),
                    "brief": f"反馈 {item_no} 已结案（原因：{reason}）。"}
        item = get_work_item(conn, principal.project_id, item_no)
        if action == "MERGE":
            item = pools.mark_duplicate(conn, principal, item, target_no)
            return {"command": "C17", "command_name": "条目生命周期", "action": action,
                    "item": work_item_row(conn, item),
                    "target": work_item_row(conn, get_work_item(conn, principal.project_id, target_no)),
                    "brief": f"条目 {item_no} 已合并到 {target_no}，源条目保留只读快照。"}
        if action == "REOPEN":
            item = pools.reopen_work_item(conn, principal, item)
        else:
            item = pools.close_work_item(conn, principal, item, payload.get("reason"))
        return {"command": "C17", "command_name": "条目生命周期", "action": action,
                "item": work_item_row(conn, item),
                "brief": f"条目 {item_no} 已{'重开' if action == 'REOPEN' else '关闭'}。"}

    async with _agent_locks[principal.member["client_id"]], _project_locks[principal.project_id]:
        data, replayed = _idem(conn, principal, f"c17_{action.lower()}", payload.get("idempotency_key"), run)
    conn.commit()
    return _ok(data, replayed)


@router.post("/commands/c18")
async def c18(payload: dict, principal: Principal = Depends(current_principal),
              conn: sqlite3.Connection = Depends(get_db)):
    """C18 移出迭代：按迭代状态与角色收敛权限，执行中移出会记录范围变更并通知执行主理。"""
    _require_agent(principal)

    def run():
        iteration_no = str(payload.get("iteration_no") or "").strip()
        item_no = str(payload.get("item_no") or "").strip()
        if not iteration_no or not item_no:
            raise ApiError("MISSING_FIELDS", "必须提供 iteration_no 与 item_no", 400,
                           {"missing": [f for f, v in (("iteration_no", iteration_no), ("item_no", item_no)) if not v]})
        iteration = _iteration_for_agent(conn, principal, iteration_no)
        updated = iteration_service.remove_iteration_item(
            conn, principal, iteration, item_no, reason=payload.get("reason")
        )
        data = iteration_row(conn, updated)
        return {"command": "C18", "command_name": "移出迭代", "iteration": data,
                "brief": f"条目 {item_no} 已从迭代 {iteration_no} 移出，状态回到待处理。"}

    async with _agent_locks[principal.member["client_id"]], _project_locks[principal.project_id]:
        data, replayed = _idem(conn, principal, "c18", payload.get("idempotency_key"), run)
    conn.commit()
    return _ok(data, replayed)


@router.post("/commands/c19/release-version")
async def c19(payload: dict, principal: Principal = Depends(current_principal),
              conn: sqlite3.Connection = Depends(get_db)):
    """C19 修正发布版本号：仅项目负责人所属 Agent，需项目开启代修正开关并带明确确认。"""
    _require_agent(principal)

    def run():
        iteration = _iteration_for_agent(conn, principal, str(payload.get("iteration_no") or ""))
        updated = iteration_service.fix_release_version(conn, principal, iteration, payload)
        data = iteration_row(conn, updated)
        return {"command": "C19", "command_name": "修正发布版本号", "iteration": data,
                "release_version": data["release_version"],
                "release_version_history": data["release_version_history"],
                "brief": (f"迭代 {data['iteration_no']} 的发布版本号已修正为 "
                          f"{data['release_version']}，本次修正已写入审计与时间线。")}

    async with _agent_locks[principal.member["client_id"]], _project_locks[principal.project_id]:
        data, replayed = _idem(conn, principal, "c19", payload.get("idempotency_key"), run)
    conn.commit()
    return _ok(data, replayed)


@router.post("/commands/c20")
async def c20(payload: dict, principal: Principal = Depends(current_principal),
              conn: sqlite3.Connection = Depends(get_db)):
    """C20 附件上传：Agent 先上传图片或文件拿 image_id / file_id，再在 C10/C11/C4 用 attachment_ids 引用。

    暂存归属固定为当前 Agent，提交时由 attach_images 校验归属并挂到目标对象；
    这样正文里只存稳定引用，不需要把 base64 塞进描述。
    """
    _require_agent(principal)

    def run():
        owner_no = str(principal.member["client_id"] or "")
        try:
            image_service.cleanup_expired_draft_images(conn)
        except Exception:  # noqa: BLE001 - 清理失败不能阻断上传
            logging.getLogger("itera").exception("C20 暂存图片清理失败，继续上传")
        image = image_service.add_image(
            conn, principal.project_id, image_service.STAGING_OWNER_TYPE, owner_no,
            str(payload.get("filename") or ""), str(payload.get("content_base64") or ""),
            principal.member_id, allow_draft=True,
        )
        reference = ("![说明](itera://image/" + image["id"] + ")" if image["is_image"]
                     else f"[{image['original_name']}](itera://file/{image['id']})")
        return {
            "command": "C20", "command_name": "附件上传",
            "image_id": image["id"], "file_id": image["id"], "attachment_id": image["id"],
            "kind": image["kind"], "is_image": image["is_image"], "attachment": image, "image": image,
            "staging_owner": {"type": image_service.STAGING_OWNER_TYPE, "no": owner_no},
            "next_step": ("把 image_id / file_id 传给 C10/C11/C4 的 attachment_ids（兼容 image_ids），"
                          f"或在正文中引用 {reference}；不要传完附件后再把 base64 放进正文。"),
            "brief": (f"{'图片' if image['is_image'] else '文件'}已上传，"
                      f"{'image_id' if image['is_image'] else 'file_id'}={image['id']}；"
                      "提交反馈/条目时用 attachment_ids 引用。"),
        }

    async with _agent_locks[principal.member["client_id"]], _project_locks[principal.project_id]:
        data, replayed = _idem(conn, principal, "c20", payload.get("idempotency_key"), run)
    conn.commit()
    return _ok(data, replayed)


@router.get("/commands")
def command_help(principal: Principal = Depends(current_principal)):
    _require_agent(principal)
    return _ok({
        "C1": {"name": "池评估", "method": "POST", "path": "/commands/c1",
               "body": {"kind": "FEEDBACK|WORKITEM（也接受中文 反馈/需求/缺陷/条目）",
                        "items": [{"feedback_no": "FB-XXX-0001", "evaluation": {}}],
                        "idempotency_key": "...",
                        "说明": ("kind=FEEDBACK 时每条用 feedback_no 评估反馈池；kind=WORKITEM 时每条用 "
                                 "item_no 评估需求/BUG 池，例如 [{\"item_no\": \"REQ-XXX-0001\", "
                                 "\"evaluation\": {}}]。两种 kind 的幂等键相互隔离。")}},
        "C2": {"name": "创建迭代", "method": "POST", "path": "/commands/c2",
               "body": {"goal_period": "第 1 周", "item_nos": [], "idempotency_key": "..."}},
        "C3": {"name": "执行迭代", "methods": {
            "LIST": "GET /commands/c3/iterations",
            "SUBMIT_REVIEW": "POST /commands/c3/submit-review",
            "ADD_ITEMS": "POST /commands/c3/add-items",
            "TAKE": "POST /commands/c3/take",
            "PACK": "POST /commands/c3/pack",
            "REVIEW": "POST /commands/c3/review",
            "SUBMIT_REPORT": "POST /commands/c3/submit-report",
            "CONFIRM": "POST /commands/c3/confirm",
            "RELEASE": "POST /commands/c3/release",
            "UPDATE_RELEASE_NOTE": "POST /commands/c3/update-release-note",
            "ABORT": "POST /commands/c3/abort"}},
        "C3_SUBMIT_REVIEW_BODY": {
            "iteration_no": "IT-XXX-0001",
            "idempotency_key": "...",
            "说明": ("仅草案可提交评审；迭代创建者、需求管理员或项目负责人可提交。"
                     "提交评审不指定评审人，之后由具备评审权限的成员评审。"),
        },
        "C3_ADD_ITEMS_BODY": {
            "iteration_no": "IT-XXX-0001",
            "item_nos": ["REQ-XXX-0001", "BUG-XXX-0002"],
            "idempotency_key": "...",
            "说明": ("草案、待评审或执行中（研发完成确认前）可追加池内待处理条目；待评审期间追加会记录范围变更痕迹；"
                     "执行中加入记为「临时加入」，并需重新提交完成报告；条目已属于其他迭代时返回 ITEM_ALREADY_IN_ITERATION。"),
        },
        "C3_REVIEW_BODY": {
            "iteration_no": "IT-XXX-0001",
            "decision": "APPROVE|REJECT",
            "comment": "评审意见；驳回时至少 20 字",
            "reject_type": "驳回类型（REJECT 时必填）",
            "proxy_confirmed": True,
            "proxy_confirmation_note": "所属自然人在会话中的明确评审表述",
            "idempotency_key": "...",
            "说明": ("评审人角色或项目负责人的 Agent 可代所属自然人评审；proxy_confirmed 必须为 true 且确认表述非空，"
                     "否则返回 REVIEW_CONFIRMATION_REQUIRED。项目关闭代评审时返回 "
                     "PROJECT_PROXY_REVIEW_DISABLED。审计记为 AGENT_PROXY。"),
        },
        "C3_SUBMIT_REPORT_BODY": {
            "iteration_no": "IT-XXX-0001",
            "report_markdown": "# 迭代概述\n...\n# 范围与条目清单\n...",
            "items_diff": [{"item_no": "REQ-XXX-0001", "diff": "一致|差异", "note": "选差异时必填"}],
            "release_note": {"add": [], "fix": [], "adjust": []},
            "memory_review": {"decision": "UPDATED|SKIPPED",
                              "memory_nos": ["MEM-XXX-0001"],
                              "reason": "SKIPPED 时必填，说明本轮为何没有产生记忆"},
            "idempotency_key": "...",
            "说明": ("执行主理提交完成报告草稿与更新说明，不改状态、不算确认。须逐条登记实现差异："
                     "选「一致」表示按需求落地（需求方源头修改后按新内容实现也算一致）；选「差异」须写明"
                     "最终实现方案与需求的差异原因。报告必须六节齐全，确认时缺节返回 COMPLETION_REPORT_INCOMPLETE；"
                     "遗漏差异返回 ITEM_DIFF_REQUIRED，差异未写说明返回 ITEM_DIFF_NOTE_REQUIRED。重复提交覆盖草稿。"
                     "必须同时提交 memory_review：UPDATED 列出本轮记忆编号，SKIPPED 写明理由；"
                     "缺失返回 MEMORY_REVIEW_REQUIRED，报告与评估整体不落库。"
                     "响应含 memory_review 指令与依据，与 C3 CONFIRM 结构一致。"),
        },
        "C3_CONFIRM_BODY": {
            "iteration_no": "IT-XXX-0001",
            "owner_confirmed": True,
            "owner_confirmation_note": "所属自然人在会话中的明确确认表述",
            "idempotency_key": "...",
            "说明": ("全流程唯一一次状态变更：确认后迭代进入 DEV_DONE / 待发布，报告定稿、更新说明落库、条目置完成。"
                     "须已有六节齐全的完成报告，否则返回 COMPLETION_REPORT_REQUIRED / COMPLETION_REPORT_INCOMPLETE；"
                     "报告未逐条登记实现差异返回 ITEM_DIFF_REQUIRED，报告提交后条目新增或原文变更返回 REPORT_OUTDATED。"
                     "仅本迭代执行主理的 Agent 可代其所属自然人确认；owner_confirmed 必须为 true 且确认表述非空。"
                     "审计只记一条 iteration_completion_confirm，含 Agent、所属自然人与确认时间。"
                     "响应含 memory_review 回显；确认前若该迭代无评估留痕返回 MEMORY_REVIEW_REQUIRED。"),
        },
        "C3_RELEASE_BODY": {
            "iteration_no": "IT-XXX-0001",
            "release_version": "1.13.1",
            "release_note": {"add": [], "fix": [], "adjust": []},
            "expected_version_no": 0,
            "owner_confirmed": True,
            "owner_confirmation_note": "项目负责人在会话中的明确发布确认表述",
            "idempotency_key": "...",
            "说明": ("仅项目负责人所属 Agent 可用，且需项目开启 allow_release_proxy。"
                     "owner_confirmed 必须为 true 且确认表述非空，否则返回 RELEASE_CONFIRMATION_REQUIRED；"
                     "项目关闭代发布时返回 PROJECT_PROXY_RELEASE_DISABLED。"
                     "发布前必须有六节齐全的完成报告。release_note 入参优先并覆盖库中说明，未传沿用当前说明；"
                     "「新增/修复/调整至少一条」的校验针对最终采用内容，空说明返回 RELEASE_NOTE_REQUIRED；"
                     "expected_version_no 与当前版本不一致时返回 RELEASE_NOTE_VERSION_CONFLICT。"
                     "审计记 iteration_release，区分 HUMAN / AGENT_PROXY，并记录更新说明版本。"),
        },
        "C3_UPDATE_RELEASE_NOTE_BODY": {
            "iteration_no": "IT-XXX-0001",
            "release_note": {"add": [], "fix": [], "adjust": []},
            "reason": "订正原因（必填，非空）",
            "expected_version_no": 1,
            "idempotency_key": "...",
            "说明": ("仅已发布迭代可订正（否则 ITERATION_NOT_RELEASED）。仅项目负责人或需求管理员可用，"
                     "Agent 按自身角色与所属自然人角色交集判定，越权返回 FORBIDDEN。"
                     "界面与 Agent 通道共用同一份数据、校验与审计；空说明返回 RELEASE_NOTE_REQUIRED，"
                     "缺原因返回 RELEASE_NOTE_REASON_REQUIRED，版本冲突返回 RELEASE_NOTE_VERSION_CONFLICT。"
                     "成功审计记 iteration_release_note_update，失败记 iteration_release_note_update_denied，"
                     "均记录 agent 与所属自然人。"),
        },
        "C3_ABORT_BODY": {
            "iteration_no": "IT-XXX-0001",
            "reason": "中止原因（必填，非空）",
            "owner_confirmed": True,
            "owner_confirmation_note": "项目负责人在会话中的明确中止授权表述",
            "idempotency_key": "...",
            "说明": ("仅项目负责人所属 Agent 可用，且需项目开启 allow_abort_proxy（默认关闭）。"
                     "仅可中止草案 / 待评审 / 已通过 / 执行中 / 研发完成的迭代；已发布或已中止返回 "
                     "ITERATION_CLOSED。缺少原因返回 ABORT_REASON_REQUIRED；缺 owner_confirmed=true 或"
                     "确认表述返回 ABORT_CONFIRMATION_REQUIRED；项目关闭开关返回 AGENT_ABORT_DISABLED。"
                     "条目处置沿用人工中止规则，审计记 iteration_abort，mode=AGENT_PROXY，"
                     "记录中止前状态、原因、Agent、所属自然人、授权凭据、时间与开关状态；"
                     "被拒绝的调用另记 iteration_abort_denied。"),
        },
        "C4": {"name": "迭代条目登记", "method": "POST", "path": "/commands/c4",
               "body": {"iteration_no": "IT-XXX-0001", "item_no": "可选，池中已有条目编号",
                        "type": "REQ|BUG（新建时必填）", "title": "新建时必填",
                        "description": "新建时必填", "conversation_summary": "...",
                        "images": [{"filename": "x.png", "content_base64": "..."}],
                        "image_ids": ["C20 返回的 image_id"],
                        "idempotency_key": "...",
                        "说明": ("池中已有条目只传 item_no 即走加入，避免重复新建；执行中加入记为临时加入。"
                                 "图片优先用 C20 上传后的 image_ids，兼容旧 content_base64；"
                                 "不要把 base64 放进正文描述。")}},
        "C5": {"name": "更新进展说明", "method": "POST", "path": "/commands/c5",
               "body": {"iteration_no": "IT-XXX-0001", "progress": "...",
                        "expected_updated_at": "...", "idempotency_key": "..."}},
        "C6": {"name": "项目记忆", "method": "POST", "path": "/commands/c6", "actions": {
            "LIST": "action=LIST，可选 kind / status，只读",
            "PROPOSE": "action=PROPOSE，提案一条记忆",
            "EVALUATE": "action=EVALUATE，内部/兜底：补录迭代记忆评估结论（正常流程随 C3 SUBMIT_REPORT 提交）",
            "CONFIRM": "action=CONFIRM，代所属自然人确认待确认记忆",
            "GET_INTRO": "action=GET_INTRO，只读：查询项目介绍当前版本与历史版本",
            "SET_INTRO": "action=SET_INTRO，编辑项目介绍；仅负责人或需求管理员（Agent 需角色交集），需 content"}},
        "C6_INTRO_BODY": {
            "action": "SET_INTRO",
            "content": "项目背景、用途与主要功能、技术栈、关键约定与边界",
            "note": "可选：变更说明",
        },
        "C6_PROPOSE_BODY": {
            "action": "PROPOSE",
            "kind": "constraint|rule|lesson|context",
            "content": "一句话正文",
            "tags": ["标签"],
            "source_iteration": "IT-XXX-0001",
            "source_item": "REQ-XXX-0001",
            "supersedes": "MEM-XXX-0001",
            "idempotency_key": "...",
            "说明": ("lesson/context 提交即生效；constraint/rule 进入待确认。"
                     "已有完全相同内容的生效中或待确认记忆时返回 MEMORY_DUPLICATE。"),
        },
        "C6_EVALUATE_BODY": {
            "action": "EVALUATE",
            "iteration_no": "IT-XXX-0001",
            "decision": "UPDATED|SKIPPED",
            "reason": "不更新时必填，说明本轮为何没有产生记忆",
            "memory_nos": ["MEM-XXX-0001"],
            "idempotency_key": "...",
            "说明": ("内部与兜底入口：正常流程在 C3 SUBMIT_REPORT 中通过 memory_review 一并提交，"
                     "无需单独调用。UPDATED 须列出本轮新增或更新的记忆编号，SKIPPED 须写明原因；"
                     "用于历史迭代补录或异常路径恢复。"),
        },
        "C6_CONFIRM_BODY": {
            "action": "CONFIRM",
            "memory_no": "MEM-XXX-0001",
            "owner_confirmed": True,
            "owner_confirmation_note": "所属自然人在会话中的明确确认表述",
            "idempotency_key": "...",
            "说明": ("只能由提案 Agent 代其所属自然人确认；缺 owner_confirmed=true 或原话时返回 "
                     "MEMORY_CONFIRMATION_REQUIRED，审计记为 AGENT_PROXY。"),
        },
        "C7": {"name": "使用教程", "method": "GET", "path": "/commands/c7",
               "query": {"topic": "接入|命令|流程|排查（可选，缺省返回使用教程全文）"},
               "说明": "只读，无副作用；返回教程内容与身份、环境回显，兼作接入连通性验证。"},
        "C8": {"name": "反馈清单查询", "method": "GET", "path": "/commands/c8/feedback",
               "query": {"feedback_no": "按编号取单条详情（可选）", "status": "状态代码或中文（可选）",
                         "q": "关键字（可选）", "page": "页码，默认 1", "page_size": "每页条数，默认 20，上限 50"},
               "说明": "只读；返回清单、状态计数、分页信息与一段可直接转述的中文摘要。"},
        "C9": {"name": "需求/BUG 清单查询", "method": "GET", "path": "/commands/c9/workitems",
                "query": {"item_no": "按编号取单条详情（可选）", "type": "REQ|BUG 或 需求|缺陷（可选）",
                          "status": "状态代码或中文（可选）", "q": "关键字（可选）",
                          "iteration_no": "只看某轮迭代（可选）", "page": "页码，默认 1",
                          "page_size": "每页条数，默认 20，上限 50"},
                "说明": "只读；返回清单、状态/类型计数、分页信息与中文摘要。"},
        "C10": {"name": "反馈代提交", "method": "POST", "path": "/commands/c10/feedback",
                "body": {"title": "...", "description": "...", "user_role": "用户是谁",
                         "scenario": "什么场景", "expectation": "要解决什么",
                         "contact": "可选",
                         "images": [{"filename": "x.png", "content_base64": "..."}],
                         "image_ids": ["C20 返回的 image_id"],
                         "idempotency_key": "...",
                         "说明": ("任何有效项目成员的 Agent 均可提交，不检查功能角色；来源记为 Agent 与其所属自然人；"
                                 "三要素缺失返回 MISSING_FIELDS 中文清单。图片优先用 C20 上传后的 image_ids，"
                                 "兼容旧 content_base64；不要把 base64 放进正文。")}},
        "C11": {"name": "需求/BUG 代提交", "method": "POST", "path": "/commands/c11/workitems",
                "body": {"type": "REQ|BUG", "title": "...", "description": "...", "user_role": "...",
                         "scenario": "...", "expectation": "...", "domain": "必填（Agent 通道）",
                         "acceptance": "必填（Agent 通道）",
                         "impact": "SINGLE|SOME|MOST|ALL", "severity": "LOW|MEDIUM|HIGH|BLOCKER",
                         "importance": False, "urgency": False,
                         "images": [{"filename": "x.png", "content_base64": "..."}],
                         "image_ids": ["C20 返回的 image_id"],
                         "idempotency_key": "..."},
                "说明": ("需 Agent 自身与所属自然人均具备功能角色（含提交者）；功能域与验收口径为 Agent 通道必填，"
                         "缺失返回 MISSING_FIELDS 并定位字段；人工页面新建/编辑则为非必填。"
                         "图片优先用 C20 上传后的 image_ids，兼容旧 content_base64；不要把 base64 放进正文。")},
        "C12": {"name": "修改条目内容", "method": "POST", "path": "/commands/c12",
                "body": {"kind": "REQ|BUG|FEEDBACK", "target_no": "REQ-XXX-0001",
                         "changes": {"title": "可选", "description": "可选", "acceptance": "可选",
                                     "type": "REQ|BUG（可选）", "domain": "可选", "impact": "可选",
                                     "severity": "可选", "importance": True, "urgency": False,
                                     "contact": "仅反馈", "environment": "仅反馈"},
                         "idempotency_key": "..."},
                "说明": ("可修改正文与属性（类型、功能域、影响面、严重度、重要/紧急度会一起变化）；"
                         "非管理员只能改自己创建（含自己 Agent 代提）的内容，需求管理员与项目负责人可改全部；"
                         "每次修改生成版本并保留初始版本与最近 5 次历史；可回退。")},
        "C13": {"name": "通知查询", "method": "GET", "path": "/commands/c13/notifications",
                "query": {"before_id": "游标，向前翻页（可选）",
                          "limit": "每页条数，默认 20，上限 50"},
                "说明": ("只读本人未读通知，返回的条目自动标为已读且不影响所属自然人；"
                         "每次自动已读写入审计摘要，不记录通知正文。")},
        "C14": {"name": "迭代条目设计信息完备度检查", "method": "GET",
                "path": "/commands/c14/design-check",
                "query": {"iteration_no": "迭代编号（必填）",
                          "detail_level": "DETAIL / SUMMARY（可选，缺省 DETAIL）"},
                "说明": ("只读：逐条检查用户/场景/期望、边界条件、验收口径、依赖与影响面四个维度，"
                         "输出缺口清单、阻断程度（阻断开发 / 可开发但需兜底 / 无缺口）与补齐建议；"
                         "不修改条目、不写审计。")},
        "C15": {"name": "修改迭代目标描述", "method": "POST", "path": "/commands/c15/goal",
                "body": {"iteration_no": "IT-XXX-0001", "goal_period": "新的目标描述",
                         "idempotency_key": "..."},
                "说明": ("草案与待评审阶段允许迭代创建者、项目负责人、需求管理员修改；"
                         "已通过、执行中（含已完成报告草稿但未确认研发完成）仅项目负责人、需求管理员可改，并通知执行主理；"
                         "确认研发完成、已发布或已中止后锁定；每次修改写审计并保留目标描述版本，"
                         "非授权角色返回 FORBIDDEN 且写审计。")},
        "C16": {"name": "反馈转正", "method": "POST", "path": "/commands/c16",
                "body": {"feedback_no": "FB-XXX-0001", "type": "REQ|BUG", "domain": "功能域",
                         "acceptance": "验收口径", "title": "可选，缺省沿用反馈标题",
                         "description": "可选，缺省沿用反馈描述", "idempotency_key": "..."},
                "说明": ("Agent 代所属自然人转正反馈，语义与人工转正一致：生成条目、建立与源反馈关联、"
                         "反馈置为已转正并记录目标编号。需项目开启 allow_agent_feedback_promote（默认关闭），"
                         "且 Agent 与所属自然人均具备项目负责人或需求管理员角色。关闭时返回 "
                         "AGENT_FEEDBACK_PROMOTE_DISABLED；已转正返回 FEEDBACK_ALREADY_PROMOTED，"
                         "已关闭返回 FEEDBACK_CLOSED；相同 idempotency_key 重放返回首次结果。")},
        "C17": {"name": "条目生命周期", "method": "POST", "path": "/commands/c17",
                "body": {"action": "CLOSE|REOPEN|MERGE（必填）",
                         "item_no": "WI-XXX-0001；CLOSE 也可传反馈编号 FB-XXX-0001（必填）",
                         "target_no": "WI-XXX-0002（MERGE 必填，兼容 merged_into）",
                         "reason": "CLOSE 关闭原因；反馈结案必填，取值见 CLOSE_REASONS",
                         "owner_confirmed": "Agent 结案反馈时须为 true",
                         "owner_confirmation_note": "Agent 结案反馈时须填写所属自然人的明确确认表述",
                         "idempotency_key": "..."},
                "说明": ("action=CLOSE 关闭未交付条目：待处理、已排期、执行中未提交报告可关闭；"
                         "已完成、已合并、已进入验收阶段的条目拒绝关闭。item_no 传 FB 编号时按反馈结案处理："
                         "原因须为「非问题/无法复现/重复/提交方撤回」，Agent 另需项目开启 "
                         "allow_agent_feedback_close（默认关闭）且 owner_confirmed=true 并留下原话。"
                         "action=REOPEN 重开并写审计。action=MERGE 一次完成关闭源条目、写入 merged_into、"
                         "解除源条目迭代关联，并迁移图片、评估意见与反馈关联；允许跨类型合并；"
                         "源条目保留只读快照；重复合并返回明确错误。仅需求管理员/项目负责人可调用；"
                         "非授权角色返回 FORBIDDEN 且写审计。反馈结案审计记 feedback_close，"
                         "mode 为 HUMAN 或 AGENT_PROXY。")},
        "C18": {"name": "移出迭代", "method": "POST", "path": "/commands/c18",
                "body": {"iteration_no": "IT-XXX-0001", "item_no": "WI-XXX-0001",
                         "reason": "可选，移出原因", "idempotency_key": "..."},
                "说明": ("已研发完成/已发布/已中止迭代禁止移出；条目已完成不可移出。已提交完成报告或"
                         "进入验收阶段仍可移出：C18 为 Agent 通道，移出后强制重交（report_needs_resubmit=1，"
                         "确认/发布前须重新提交完成报告）；人工网页移出只做软提示，不强制重交。"
                         "草案/待评审：迭代创建者、项目负责人、需求管理员可移出；已通过/执行中：仅"
                         "项目负责人、需求管理员可移出并记录范围变更、通知执行主理；执行主理只能发起"
                         "移出请求（REMOVE_REQUEST_REQUIRED）。移出后条目回到待处理，并写入审计（谁、何时、原因、来源）。")},
        "C19": {"name": "修正发布版本号", "method": "POST", "path": "/commands/c19/release-version",
                "body": {"iteration_no": "IT-XXX-0001", "release_version": "1.13.1",
                         "reason": "修正原因（必填，非空）",
                         "owner_confirmed": True,
                         "owner_confirmation_note": "项目负责人在会话中的明确确认表述",
                         "idempotency_key": "..."},
                "说明": ("仅已发布迭代可修正；仅项目负责人所属 Agent 可用，且需项目开启 "
                         "allow_release_version_fix_proxy（默认关闭）。版本号只作为记录字段，不限制格式；"
                         "仅裁剪首尾空白、要求非空且不超过 100 字符，同项目内按字符串相等唯一；"
                         "允许为空值补录但不允许修正为空；必须填写原因。owner_confirmed 必须为 true 且"
                         "确认表述非空，否则返回 RELEASE_VERSION_FIX_CONFIRMATION_REQUIRED；项目关闭开关"
                         "返回 PROJECT_PROXY_RELEASE_VERSION_FIX_DISABLED；非已发布迭代返回 "
                         "ITERATION_NOT_RELEASED。审计记 iteration_release_version_fix，"
                         "保留原值、新值、操作者、所属自然人、时间、授权方式与原因。")},
        "C20": {"name": "附件上传", "method": "POST", "path": "/commands/c20",
                "body": {"filename": "x.png", "content_base64": "...", "idempotency_key": "..."},
                "说明": ("Agent 先上传图片或文件拿 image_id / file_id，再在 C10/C11/C4 用 attachment_ids"
                         "（兼容 image_ids）引用；暂存归属为当前 Agent，提交时校验归属后挂到目标对象。"
                         "图片单张 ≤10MB，文件单个 ≤50MB；允许 pdf/office/文本/日志/zip/录屏，"
                         "禁止 exe/bat/cmd/sh/ps1/js/html/svg；不要把 base64 放进正文。"
                         "正文插图用 ![说明](itera://image/<image_id>)，渲染时自动换成当前签名链接。")},
    })
