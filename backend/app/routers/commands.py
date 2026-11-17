"""Agent 八条命令：C1 反馈池评估、C2 需求池评估、C3 创建迭代、
C4 执行迭代、C5 迭代条目登记、C6 更新进展说明、C7 记忆提案、C8 使用教程。

这里只做参数整理与权限入口，业务规则全部在 services 层。
"""

from __future__ import annotations

import asyncio
import sqlite3
from collections import defaultdict

from fastapi import APIRouter, Depends

from ..auth import Principal, current_principal, is_observer
from ..common import ApiError, dump_json, load_json, utcnow
from ..config import (
    AGENT_CONCURRENCY,
    AGENT_DOC_VERSION,
    AGENT_TOOL_COUNT,
    APP_VERSION,
    PROJECT_CONCURRENCY,
)
from ..constants import (
    ITERATION_STATUS_LABELS,
    OPEN_ITERATION_STATUSES,
    ROLE_ADMIN,
    ROLE_EXECUTOR,
    ROLE_REQUIREMENT_ADMIN,
)
from ..database import get_db
from ..presenters import iteration_row, work_item_row
from ..services import agent_docs
from ..services import images as image_service
from ..services import pools
from ..services import iterations as iteration_service
from ..services import memory as memory_service
from ..store import get_feedback, get_iteration_by_no, get_work_item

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


def _reject_observer_agent(principal: Principal) -> None:
    # 观察者判定按角色集合包含关系，而不是“恰好只有 observer”：Agent 角色会带上 agent_member，
    # 还可能叠加所属自然人的角色（见 auth.is_observer）。
    if is_observer(principal):
        raise ApiError("FORBIDDEN", "观察者只读，不能执行该命令", 403, {"required_role": "非观察者"})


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


@router.post("/commands/c1")
async def c1(payload: dict, principal: Principal = Depends(current_principal),
             conn: sqlite3.Connection = Depends(get_db)):
    _require_agent(principal)
    _reject_observer_agent(principal)

    def run():
        items = payload.get("items")
        if not isinstance(items, list) or not items:
            raise ApiError("MISSING_ITEMS", "C1 需要 items 数组", 400)
        results = []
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
        return {"command": "C1", "command_name": "反馈池评估", "results": results}

    async with _agent_locks[principal.member["client_id"]], _project_locks[principal.project_id]:
        data, replayed = _idem(conn, principal, "c1", payload.get("idempotency_key"), run)
    return _ok(data, replayed)


@router.post("/commands/c2")
async def c2(payload: dict, principal: Principal = Depends(current_principal),
             conn: sqlite3.Connection = Depends(get_db)):
    _require_agent(principal)
    _reject_observer_agent(principal)

    def run():
        items = payload.get("items")
        if not isinstance(items, list) or not items:
            raise ApiError("MISSING_ITEMS", "C2 需要 items 数组", 400)
        results = []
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
        return {"command": "C2", "command_name": "需求池评估", "results": results}

    async with _agent_locks[principal.member["client_id"]], _project_locks[principal.project_id]:
        data, replayed = _idem(conn, principal, "c2", payload.get("idempotency_key"), run)
    return _ok(data, replayed)


@router.post("/commands/c3")
async def c3(payload: dict, principal: Principal = Depends(current_principal),
             conn: sqlite3.Connection = Depends(get_db)):
    _require_agent(principal)
    _require_agent_role(principal, ROLE_EXECUTOR, ROLE_REQUIREMENT_ADMIN, ROLE_ADMIN)

    def run():
        iteration, warnings = iteration_service.create_agent_draft(
            conn, principal, principal.project, payload
        )
        data = iteration_row(conn, iteration)
        data["warnings"] = warnings
        data["command"] = "C3"
        data["command_name"] = "创建迭代"
        return data

    async with _agent_locks[principal.member["client_id"]], _project_locks[principal.project_id]:
        data, replayed = _idem(conn, principal, "c3", payload.get("idempotency_key"), run)
    return _ok(data, replayed)


@router.get("/commands/c4/iterations")
def c4_list(principal: Principal = Depends(current_principal), conn: sqlite3.Connection = Depends(get_db)):
    _require_agent(principal)
    marks = ",".join("?" for _ in OPEN_ITERATION_STATUSES)
    rows = conn.execute(
        f"SELECT * FROM iterations WHERE project_id = ? AND status IN ({marks}) ORDER BY id DESC",
        (principal.project_id, *OPEN_ITERATION_STATUSES),
    ).fetchall()
    items = []
    for row in rows:
        data = iteration_row(conn, row, with_items=False)
        data["status_label"] = ITERATION_STATUS_LABELS.get(row["status"], row["status"])
        data["takeable"] = row["status"] == "APPROVED"
        data["is_executor"] = row["executor_member_id"] == principal.member_id
        items.append(data)
    return _ok({"command": "C4", "command_name": "执行迭代", "action": "LIST", "items": items})


@router.post("/commands/c4/take")
async def c4_take(payload: dict, principal: Principal = Depends(current_principal),
                  conn: sqlite3.Connection = Depends(get_db)):
    _require_agent(principal)
    _require_agent_role(principal, ROLE_EXECUTOR)

    def run():
        iteration = _iteration_for_agent(conn, principal, str(payload.get("iteration_no") or ""))
        pack = iteration_service.take_iteration(conn, principal, iteration)
        return {"command": "C4", "command_name": "执行迭代", "action": "TAKE", "pack": pack}

    async with _agent_locks[principal.member["client_id"]], _project_locks[principal.project_id]:
        data, replayed = _idem(conn, principal, "c4_take", payload.get("idempotency_key"), run)
    return _ok(data, replayed)


@router.post("/commands/c4/pack")
async def c4_pack(payload: dict, principal: Principal = Depends(current_principal),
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
        return {"command": "C4", "command_name": "执行迭代", "action": "PACK",
                "pack": iteration_service.task_pack(conn, iteration, payload.get("since"))}

    async with _agent_locks[principal.member["client_id"]], _project_locks[principal.project_id]:
        data, replayed = _idem(conn, principal, "c4_pack", payload.get("idempotency_key"), run)
    return _ok(data, replayed)


@router.post("/commands/c4/complete")
async def c4_complete(payload: dict, principal: Principal = Depends(current_principal),
                      conn: sqlite3.Connection = Depends(get_db)):
    _require_agent(principal)

    def run():
        iteration = _iteration_for_agent(conn, principal, str(payload.get("iteration_no") or ""))
        updated = iteration_service.complete_iteration(conn, principal, iteration, payload)
        for entry in payload.get("images") or []:
            if isinstance(entry, dict):
                image_service.add_image(
                    conn, principal.project_id, "report", updated["iteration_no"],
                    str(entry.get("filename") or ""), str(entry.get("content_base64") or ""),
                    principal.member_id,
                )
        memories, memory_meta = memory_service.active_memories_for_iteration(conn, updated)
        report = iteration_service.report_payload(conn, updated)
        return {"command": "C4", "command_name": "执行迭代", "action": "COMPLETE",
                "iteration": iteration_row(conn, updated),
                "has_report": report["has_report"],
                "report_chars": report["chars"],
                "missing_sections": report["missing_sections"],
                "missing_section_names": report["missing_sections"],
                "warnings": report["missing_sections"],
                "report_url": f"/api/iterations/{updated['iteration_no']}/report",
                "report_download_url": f"/api/iterations/{updated['iteration_no']}/report/raw",
                "memories": memories,
                "memory_meta": memory_meta,
                "progress_overview": memory_service.overview_payload(conn, principal.project_id)}

    async with _agent_locks[principal.member["client_id"]], _project_locks[principal.project_id]:
        data, replayed = _idem(conn, principal, "c4_complete", payload.get("idempotency_key"), run)
    return _ok(data, replayed)


@router.post("/commands/c5")
async def c5(payload: dict, principal: Principal = Depends(current_principal),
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
        data = work_item_row(conn, item)
        return {"command": "C5", "command_name": "迭代条目登记", "iteration_no": iteration["iteration_no"],
                "item": data, "owner": iteration["executor_owner_member_id"] and
                {"member_id": iteration["executor_owner_member_id"]}}

    async with _agent_locks[principal.member["client_id"]], _project_locks[principal.project_id]:
        data, replayed = _idem(conn, principal, "c5", payload.get("idempotency_key"), run)
    return _ok(data, replayed)


@router.post("/commands/c6")
async def c6(payload: dict, principal: Principal = Depends(current_principal),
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
        return {"command": "C6", "command_name": "更新进展说明", **result}

    async with _agent_locks[principal.member["client_id"]], _project_locks[principal.project_id]:
        data, replayed = _idem(conn, principal, "c6", payload.get("idempotency_key"), run)
    return _ok(data, replayed)


@router.post("/commands/c7")
async def c7(payload: dict, principal: Principal = Depends(current_principal),
             conn: sqlite3.Connection = Depends(get_db)):
    _require_agent(principal)
    _reject_observer_agent(principal)

    def run():
        result = memory_service.propose(conn, principal, payload)
        return {"command": "C7", "command_name": "记忆提案", **result}

    async with _agent_locks[principal.member["client_id"]], _project_locks[principal.project_id]:
        data, replayed = _idem(conn, principal, "c7", payload.get("idempotency_key"), run)
    return _ok(data, replayed)


_C8_TOPICS = {
    "接入": ("onboarding", ()),
    "onboarding": ("onboarding", ()),
    "命令": ("usage", ("命令清单",)),
    "commands": ("usage", ("命令清单",)),
    "流程": ("usage", ("典型流程", "最小闭环")),
    "flows": ("usage", ("典型流程", "最小闭环")),
    "排查": ("troubleshooting", ()),
    "troubleshooting": ("troubleshooting", ()),
}
_C8_TOPIC_NAMES = ("接入", "命令", "流程", "排查")


@router.get("/commands/c8")
def c8(topic: str | None = None, principal: Principal = Depends(current_principal),
       conn: sqlite3.Connection = Depends(get_db)):
    """C8 使用教程：只读返回教程内容，并回显身份与环境，兼作接入连通性验证。"""
    _require_agent(principal)
    raw = str(topic or "").strip()
    key = raw.lower() if raw.isascii() else raw
    if raw and key not in _C8_TOPICS:
        raise ApiError("INVALID_TOPIC", "主题只能是 接入 / 命令 / 流程 / 排查", 400,
                       {"allowed_topics": list(_C8_TOPIC_NAMES)})
    doc_id, keywords = _C8_TOPICS.get(key, ("usage", ()))
    page = agent_docs.doc_page(doc_id, with_markdown=False)
    owner = None
    if principal.owner_member_id:
        row = conn.execute("SELECT id, name FROM members WHERE id = ?",
                           (principal.owner_member_id,)).fetchone()
        if row:
            owner = {"member_id": int(row["id"]), "name": row["name"]}
    return _ok({
        "command": "C8",
        "command_name": "使用教程",
        "topic": raw or "all",
        "topics": list(_C8_TOPIC_NAMES),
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


@router.get("/commands")
def command_help(principal: Principal = Depends(current_principal)):
    _require_agent(principal)
    return _ok({
        "C1": {"name": "反馈池评估", "method": "POST", "path": "/commands/c1",
               "body": {"items": [{"feedback_no": "FB-XXX-0001", "evaluation": {}}],
                        "idempotency_key": "..."}},
        "C2": {"name": "需求池评估", "method": "POST", "path": "/commands/c2",
               "body": {"items": [{"item_no": "REQ-XXX-0001", "evaluation": {}}],
                        "idempotency_key": "..."}},
        "C3": {"name": "创建迭代", "method": "POST", "path": "/commands/c3",
               "body": {"goal_period": "第 1 周", "item_nos": [], "idempotency_key": "..."}},
        "C4": {"name": "执行迭代", "methods": {
            "LIST": "GET /commands/c4/iterations",
            "TAKE": "POST /commands/c4/take",
            "PACK": "POST /commands/c4/pack",
            "COMPLETE": "POST /commands/c4/complete"}},
        "C4_COMPLETE_BODY": {
            "iteration_no": "IT-XXX-0001",
            "completion_report": {"markdown": "# 迭代概述\n...\n# 范围与条目清单\n..."},
            "release_note": {"add": [], "fix": [], "adjust": []},
            "idempotency_key": "...",
            "说明": "completion_report 为完整 Markdown 文档；六节骨架缺节只提示、不拦截完成。",
        },
        "C5": {"name": "迭代条目登记", "method": "POST", "path": "/commands/c5",
               "body": {"iteration_no": "IT-XXX-0001", "type": "BUG", "title": "...",
                        "description": "...", "conversation_summary": "...", "idempotency_key": "..."}},
        "C6": {"name": "更新进展说明", "method": "POST", "path": "/commands/c6",
               "body": {"iteration_no": "IT-XXX-0001", "progress": "...",
                        "expected_updated_at": "...", "idempotency_key": "..."}},
        "C7": {"name": "记忆提案", "method": "POST", "path": "/commands/c7",
               "body": {"kind": "constraint|rule|lesson|context", "content": "一句话正文",
                        "tags": ["标签"], "source_iteration": "IT-XXX-0001",
                        "source_item": "REQ-XXX-0001", "supersedes": "MEM-XXX-0001",
                        "idempotency_key": "..."}},
        "C8": {"name": "使用教程", "method": "GET", "path": "/commands/c8",
               "query": {"topic": "接入|命令|流程|排查（可选，缺省返回使用教程全文）"},
               "说明": "只读，无副作用；返回教程内容与身份、环境回显，兼作接入连通性验证。"},
    })
