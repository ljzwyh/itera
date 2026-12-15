"""itera MCP 薄适配层。

只做协议转换：把二十条 Agent 命令映射成二十个 MCP 工具，透传凭证到 HTTP 内核。
不承载业务规则、不直连数据库、不缓存、不重试、不二次鉴权、不另记审计。

本文件同时被两种运行方式复用：
- 本地 stdio：`python mcp_adapter/server.py`，通过环境变量读取地址与 token；
- 服务端远程：`backend/app/mcp_remote.py` 调用 `build_server()`，凭证来自请求头。
"""

from __future__ import annotations

import json
import os
from typing import Any, Awaitable, Callable, Literal
from urllib.parse import quote, urlencode

import anyio
import httpx
from mcp.server.mcpserver import Image, MCPServer
from mcp.server.mcpserver.exceptions import ToolError

__version__ = "2.1.0"

RequestFn = Callable[[str, str, dict | None], Awaitable[str]]
# 本机缩略图读取器：入参是结果里的图片对象，返回 JPEG 字节；返回 None 表示读取失败。
ThumbLoader = Callable[[dict], bytes | None]

TIMEOUT = float(os.environ.get("ITERA_TIMEOUT", "120"))
MAX_IMAGE_BLOCKS = 3

INSTRUCTIONS = (
    "itera 的二十条 Agent 命令工具。凭证由调用方透传，工具本身不做鉴权、不缓存、不重试；"
    "业务规则与审计均由 itera 内核负责。"
)


def _query(params: dict[str, Any]) -> str:
    """把可选参数拼成查询串，空值跳过。"""
    pairs = [(key, value) for key, value in params.items() if value is not None and value != ""]
    return f"?{urlencode(pairs)}" if pairs else ""


async def http_request(method: str, path: str, payload: dict | None, *,
                       base_url: str, token: str) -> str:
    """把一次工具调用转成 itera 命令接口请求；两种模式共用这段协议适配。"""
    if not token:
        raise ToolError(json.dumps({"code": "UNAUTHENTICATED", "message": "未配置 Agent 凭证"},
                                   ensure_ascii=False))
    headers = {"Authorization": f"Bearer {token}"}
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT) as client:
            response = await client.request(method, f"{base_url.rstrip('/')}{path}",
                                            json=payload, headers=headers)
    except httpx.HTTPError as exc:
        raise ToolError(json.dumps({
            "code": "UPSTREAM_UNAVAILABLE", "message": f"请求 itera 失败：{exc}",
        }, ensure_ascii=False)) from exc
    try:
        body = response.json()
    except ValueError:
        raise ToolError(json.dumps({
            "code": "UPSTREAM_INVALID_RESPONSE",
            "message": f"itera 返回非 JSON（HTTP {response.status_code}）：{response.text[:500]}",
            "http_status": response.status_code,
        }, ensure_ascii=False))
    if response.status_code >= 400 or not body.get("ok"):
        error = body.get("error") or {}
        # 原样带回内核拒绝码与可读原因，MCP 客户端据此可编程处理，而不是只看到泛化失败。
        raise ToolError(json.dumps({
            "http_status": response.status_code,
            "code": error.get("code", "HTTP_ERROR"),
            "message": error.get("message", response.text[:500]),
            "details": error.get("details"),
        }, ensure_ascii=False))
    return json.dumps(body, ensure_ascii=False)


def _collect_images(node: Any, found: list[dict]) -> None:
    if isinstance(node, dict):
        if node.get("id") and node.get("signed_thumb_url") and str(node.get("mime", "")).startswith("image/"):
            found.append(node)
        for value in node.values():
            _collect_images(value, found)
    elif isinstance(node, list):
        for value in node:
            _collect_images(value, found)


async def _fetch_thumb(url: str) -> bytes | None:
    """stdio 模式的兜底：没有本机存储时才按签名链接回源。"""
    if not url:
        return None
    try:
        async with httpx.AsyncClient(timeout=TIMEOUT) as client:
            response = await client.get(url)
    except httpx.HTTPError:
        return None
    if response.status_code == 200 and response.content:
        return response.content
    return None


async def _with_images(text: str, thumb_loader: ThumbLoader | None = None) -> list[str | Image]:
    """把结果里的图片变成 MCP 图片内容块：最多 3 张缩略图，其余仅保留签名链接。

    远程模式下由 `thumb_loader` 直接读取本机缩略图文件，不再依赖 PUBLIC_URL / localhost /
    容器网络名；stdio 模式没有本机存储时才回退到签名缩略图链接。
    """
    try:
        payload = json.loads(text)
    except ValueError:
        return [text]
    found: list[dict] = []
    _collect_images(payload, found)
    unique: dict[str, dict] = {}
    for image in found:
        unique.setdefault(str(image.get("id")), image)
    picked = list(unique.values())[:MAX_IMAGE_BLOCKS]
    contents: list[str | Image] = [text]
    for image in picked:
        if thumb_loader is not None:
            try:
                data = await anyio.to_thread.run_sync(thumb_loader, image)
            except Exception:
                data = None
        else:
            data = await _fetch_thumb(str(image.get("signed_thumb_url") or ""))
        if data:
            contents.append(Image(data=data, format="jpeg"))
    attached = len(contents) - 1
    if unique:
        if attached:
            hint = f"图片 {len(unique)} 张；已附缩略图内容块 {attached} 张（最长边 ≤1600px、≤300KB）。"
            if attached < len(picked):
                hint += f"另有 {len(picked) - attached} 张缩略图读取失败，仅提供签名链接。"
        else:
            hint = f"图片 {len(unique)} 张；本次未能读取缩略图，未附图片内容块。"
        hint += "其余图片及原图请用 images[].signed_url / images[].signed_thumb_url 获取，链接 15 分钟内有效。"
        warning = next((str(i.get("signed_url_warning")) for i in unique.values()
                        if i.get("signed_url_warning")), None)
        if warning:
            hint += f" 注意：{warning}"
        contents.append(hint)
    return contents


def build_server(request: RequestFn, thumb_loader: ThumbLoader | None = None) -> MCPServer:
    """注册二十个工具并返回 MCPServer；request 负责把调用送到业务内核。"""
    mcp = MCPServer(
        name="itera",
        title="itera 智能迭代系统",
        version=__version__,
        instructions=INSTRUCTIONS,
    )

    async def with_images(text: str) -> list[str | Image]:
        return await _with_images(text, thumb_loader)

    @mcp.tool(
        name="c1_pool_evaluate",
        description=(
            "C1 池评估：对池内条目写入评估结论。kind=FEEDBACK 评估问题反馈池（items 用 feedback_no），"
            "kind=WORKITEM 评估需求/BUG 池（items 用 item_no）；权限均为 Agent + 非只读。"
        ),
    )
    async def c1_pool_evaluate(
        kind: Literal["FEEDBACK", "WORKITEM"],
        items: list[dict[str, Any]],
        idempotency_key: str,
    ) -> list[str | Image]:
        return await with_images(await request("POST", "/commands/c1", {
            "kind": kind,
            "items": items,
            "idempotency_key": idempotency_key,
        }))

    @mcp.tool(name="c2_iteration_create", description="C2 创建迭代：从需求/BUG 池组成草案，返回条目与未入选理由。")
    async def c2_iteration_create(goal_period: str | None = None, item_nos: list[str] | None = None,
                                  deferred: list[dict[str, Any]] | None = None,
                                  idempotency_key: str = "") -> list[str | Image]:
        return await with_images(await request("POST", "/commands/c2", {
            "goal_period": goal_period,
            "item_nos": item_nos,
            "deferred": deferred,
            "idempotency_key": idempotency_key,
        }))

    @mcp.tool(
        name="c3_iteration_execute",
        description=(
            "C3 执行迭代：action=LIST 默认列出活跃迭代（草案/待评审/已通过/执行中/研发完成），"
            "可传 iteration_no 精确回查（含已发布/已中止）或 status=RELEASED 列出已发布迭代，"
            "返回 release_version、release_note（含 adopted）、released_by、released_at 与 release mode；"
            "SUBMIT_REVIEW 把草案提交评审（不指定评审人，"
            "之后由具备评审权限的成员评审）；ADD_ITEMS 在草案、待评审或执行中（研发完成确认前）把池内待处理条目加入迭代"
            "（item_nos，待评审阶段的追加会留下范围变更痕迹，执行中加入记为临时加入并需重新提交完成报告）；"
            "TAKE 接取指定迭代；PACK 重新获取任务包（可带 since 增量）；"
            "REVIEW 由具备评审权限成员所属自然人的 Agent 代提交评审结论（decision=APPROVE/REJECT），"
            "须 proxy_confirmed=true 且 proxy_confirmation_note 非空，项目关闭代评审时会被拒绝；"
            "SUBMIT_REPORT 一次提交完成报告草稿、更新说明与记忆评估（不改状态；报告须六节齐全，"
            "并逐条传 items_diff：{item_no, diff: 一致|差异, note}，选差异必须写 note；"
            "memory_review 必填：{decision: UPDATED|SKIPPED, memory_nos, reason}，"
            "缺失或 SKIPPED 无理由会被拒绝且报告不落库）；"
            "CONFIRM 由责任主理确认研发完成，是全流程唯一一次状态变更，须先有完成报告与逐条实现差异，"
            "报告提交后条目有新增或内容变化会返回 REPORT_OUTDATED；"
            "Agent 代确认须传 owner_confirmed=true 与 owner_confirmation_note；"
            "RELEASE 由项目负责人所属 Agent 代发布，须项目开启代发布开关，"
            "并传 owner_confirmed=true 与 owner_confirmation_note；发布必须同时传 release_version"
            "（只记录版本号，不限制格式：仅裁剪首尾空白、非空、上限 100 字符，同项目内按字符串相等唯一，"
            "发布后不可修改）；"
            "可传 release_note 覆盖库中当前说明，未传沿用；发布前按最终采用内容校验"
            "新增/修复/调整至少一条；expected_version_no 用于更新说明并发校验；"
            "UPDATE_RELEASE_NOTE 订正已发布迭代的更新说明，仅项目负责人/需求管理员（Agent 按角色交集），"
            "须传 release_note 与 reason，可选 expected_version_no；"
            "ABORT 由项目负责人所属 Agent 代为中止非终态迭代，须项目开启 allow_abort_proxy（默认关闭），"
            "传 reason、owner_confirmed=true 与 owner_confirmation_note；"
            "报告用 report_markdown 传入，旧字段 completion_report 仍兼容；"
            "images 可传 [{filename, content_base64}] 作为完成报告图片；"
            "SUBMIT_REPORT 与 CONFIRM 的响应都含 memory_review；CONFIRM 对无评估留痕的迭代返回 "
            "MEMORY_REVIEW_REQUIRED。"
        ),
    )
    async def c3_iteration_execute(
        action: Literal["LIST", "SUBMIT_REVIEW", "ADD_ITEMS", "TAKE", "PACK", "REVIEW",
                        "SUBMIT_REPORT", "CONFIRM", "RELEASE", "UPDATE_RELEASE_NOTE", "ABORT"],
        iteration_no: str | None = None,
        status: str | None = None,
        item_nos: list[str] | None = None,
        since: str | None = None,
        report_markdown: str | None = None,
        completion_report: dict[str, Any] | str | None = None,
        items_diff: list[dict[str, Any]] | None = None,
        memory_review: dict[str, Any] | None = None,
        release_note: dict[str, Any] | str | None = None,
        release_version: str | None = None,
        expected_version_no: int | None = None,
        decision: str | None = None,
        comment: str | None = None,
        reject_type: str | None = None,
        reason: str | None = None,
        proxy_confirmed: bool = False,
        proxy_confirmation_note: str | None = None,
        owner_confirmed: bool = False,
        owner_confirmation_note: str | None = None,
        images: list[dict[str, Any]] | None = None,
        idempotency_key: str = "",
    ) -> list[str | Image]:
        if action == "LIST":
            # 可按 iteration_no 精确回查（含已发布/已中止），或按 status=RELEASED 列出已发布迭代。
            query = _query({"iteration_no": (iteration_no or "").strip(),
                            "status": (status or "").strip()})
            return await with_images(await request("GET", f"/commands/c3/iterations{query}", None))
        if action == "RELEASE" and not str(release_version or "").strip():
            raise ToolError(json.dumps({
                "code": "RELEASE_VERSION_REQUIRED",
                "message": "发布迭代必须同时传 release_version（仅裁剪首尾空白后非空，最多 100 字符）",
            }, ensure_ascii=False))
        if not iteration_no:
            raise ToolError(json.dumps({"code": "MISSING_ITERATION_NO",
                                        "message": "action 为 SUBMIT_REVIEW/ADD_ITEMS/TAKE/PACK/REVIEW/"
                                                   "SUBMIT_REPORT/CONFIRM/RELEASE/UPDATE_RELEASE_NOTE/"
                                                   "ABORT 时必须提供 iteration_no"},
                                       ensure_ascii=False))
        payload: dict[str, Any] = {"iteration_no": iteration_no, "idempotency_key": idempotency_key}
        path = {"SUBMIT_REVIEW": "/commands/c3/submit-review",
                "ADD_ITEMS": "/commands/c3/add-items",
                "TAKE": "/commands/c3/take", "PACK": "/commands/c3/pack",
                "REVIEW": "/commands/c3/review",
                "SUBMIT_REPORT": "/commands/c3/submit-report",
                "CONFIRM": "/commands/c3/confirm", "RELEASE": "/commands/c3/release",
                "UPDATE_RELEASE_NOTE": "/commands/c3/update-release-note",
                "ABORT": "/commands/c3/abort"}[action]
        if action == "ADD_ITEMS":
            payload["item_nos"] = item_nos
        if action == "PACK":
            payload["since"] = since
        if action == "REVIEW":
            payload["decision"] = decision
            payload["comment"] = comment
            payload["reject_type"] = reject_type
            payload["proxy_confirmed"] = proxy_confirmed
            payload["proxy_confirmation_note"] = proxy_confirmation_note
        if action in ("CONFIRM", "RELEASE", "ABORT"):
            payload["owner_confirmed"] = owner_confirmed
            payload["owner_confirmation_note"] = owner_confirmation_note
        if action == "RELEASE":
            payload["release_version"] = release_version
            payload["release_note"] = release_note
            if expected_version_no is not None:
                payload["expected_version_no"] = expected_version_no
        if action == "UPDATE_RELEASE_NOTE":
            payload["release_note"] = release_note
            payload["reason"] = reason
            if expected_version_no is not None:
                payload["expected_version_no"] = expected_version_no
        if action == "ABORT":
            payload["reason"] = reason
        if action == "SUBMIT_REPORT":
            if report_markdown is not None:
                payload["report_markdown"] = report_markdown
            payload["completion_report"] = completion_report
            payload["items_diff"] = items_diff
            payload["memory_review"] = memory_review
            payload["release_note"] = release_note
            payload["images"] = images
        return await with_images(await request("POST", path, payload))

    @mcp.tool(
        name="c4_iteration_item_submit",
        description=(
            "C4 迭代条目登记：由 Agent 把与所属人对话中提到的 BUG 或需求变更登记进当前迭代。"
            "仅在迭代处于执行中且调用者是本迭代执行主理时可用。"
            "新建条目传 type/title/description；池中已有条目只传 item_no 即走加入，避免重复新建。"
            "执行中加入的条目记为「临时加入」，并需重新提交完成报告。"
            "附件先用 C20 上传拿 image_id/file_id，再传 attachment_ids（兼容 image_ids）；"
            "旧 images=[{filename, content_base64}] 仍兼容。"
            "单条最多 6 个附件、图片单张 ≤10MB、文件单个 ≤50MB；不要把 base64 放进正文描述。"
        ),
    )
    async def c4_iteration_item_submit(
        iteration_no: str,
        idempotency_key: str,
        item_no: str | None = None,
        type: Literal["REQ", "BUG"] | None = None,
        title: str | None = None,
        description: str | None = None,
        domain: str | None = None,
        acceptance: str | None = None,
        impact: str | None = None,
        severity: str | None = None,
        importance: bool = False,
        urgency: bool = False,
        prereq_note: str | None = None,
        conversation_summary: str | None = None,
        images: list[dict[str, Any]] | None = None,
        image_ids: list[str] | None = None,
        attachment_ids: list[str] | None = None,
    ) -> list[str | Image]:
        if item_no:
            payload: dict[str, Any] = {"iteration_no": iteration_no, "item_no": item_no,
                                       "idempotency_key": idempotency_key}
        else:
            if not type or not title or not description:
                raise ToolError(json.dumps({"code": "MISSING_FIELDS",
                                            "message": "新建条目须提供 type、title、description；"
                                                       "池中已有条目请传 item_no"},
                                           ensure_ascii=False))
            payload = {
                "iteration_no": iteration_no,
                "type": type,
                "title": title,
                "description": description,
                "domain": domain,
                "acceptance": acceptance,
                "impact": impact,
                "severity": severity,
                "importance": importance,
                "urgency": urgency,
                "prereq_note": prereq_note,
                "conversation_summary": conversation_summary,
                "idempotency_key": idempotency_key,
            }
        payload["images"] = images
        payload["image_ids"] = image_ids
        payload["attachment_ids"] = attachment_ids
        return await with_images(await request("POST", "/commands/c4", payload))

    @mcp.tool(
        name="c5_iteration_progress_update",
        description="C5 更新进展说明：覆盖本迭代的一句话进展，返回被覆盖的上一句；不改阶段与状态。",
    )
    async def c5_iteration_progress_update(iteration_no: str, progress: str, idempotency_key: str,
                                           expected_updated_at: str | None = None) -> list[str | Image]:
        return await with_images(await request("POST", "/commands/c5", {
            "iteration_no": iteration_no,
            "progress": progress,
            "expected_updated_at": expected_updated_at,
            "idempotency_key": idempotency_key,
        }))

    @mcp.tool(
        name="c6_memory_propose",
        description=(
            "C6 项目记忆（工具名 c6_memory_propose，按 action 分派）："
            "PROPOSE 提案，kind=lesson/context 提交即生效，constraint/rule 进入待确认；"
            "LIST 查询生效/待确认记忆；EVALUATE 记录迭代完成后的记忆评估结论"
            "（UPDATED 列出本轮记忆，或 SKIPPED 写明不更新原因）；"
            "CONFIRM 代所属自然人确认待确认记忆，须 owner_confirmed=true 且带确认原话；"
            "GET_INTRO 查询项目介绍当前版本与历史版本；SET_INTRO 编辑项目介绍"
            "（仅负责人或需求管理员，Agent 需角色交集，须传 content/note）。"
            "C3 SUBMIT_REPORT / CONFIRM 的响应含 memory_review；正常流程随 SUBMIT_REPORT 一并提交评估，"
            "EVALUATE 仅用于历史数据补录或异常路径兜底。"
        ),
    )
    async def c6_memory_propose(
        action: Literal["LIST", "PROPOSE", "EVALUATE", "CONFIRM", "GET_INTRO", "SET_INTRO"] = "PROPOSE",
        kind: Literal["constraint", "rule", "lesson", "context"] | None = None,
        content: str | None = None,
        idempotency_key: str | None = None,
        tags: list[str] | None = None,
        source_iteration: str | None = None,
        source_item: str | None = None,
        supersedes: str | None = None,
        status: str | None = None,
        iteration_no: str | None = None,
        decision: Literal["UPDATED", "SKIPPED"] | None = None,
        reason: str | None = None,
        memory_nos: list[str] | None = None,
        memory_no: str | None = None,
        note: str | None = None,
        owner_confirmed: bool | None = None,
        owner_confirmation_note: str | None = None,
    ) -> list[str | Image]:
        return await with_images(await request("POST", "/commands/c6", {
            "action": action,
            "kind": kind,
            "content": content,
            "tags": tags,
            "source_iteration": source_iteration,
            "source_item": source_item,
            "supersedes": supersedes,
            "status": status,
            "iteration_no": iteration_no,
            "decision": decision,
            "reason": reason,
            "memory_nos": memory_nos,
            "memory_no": memory_no,
            "note": note,
            "owner_confirmed": owner_confirmed,
            "owner_confirmation_note": owner_confirmation_note,
            "idempotency_key": idempotency_key,
        }))

    @mcp.tool(
        name="c7_usage_guide",
        description=(
            "C7 使用教程：只读、无副作用。返回 itera 的使用教程（命令清单、典型流程、排查说明），"
            "并回显当前身份与环境：服务器版本、Agent 标识与名称、所属自然人、当前项目、可用工具数、文档版本。"
            "topic 可选 接入/命令/流程/排查；缺省返回使用教程全文。该命令同时用于验证接入是否连通。"
        ),
    )
    async def c7_usage_guide(topic: str | None = None) -> list[str | Image]:
        path = "/commands/c7"
        if topic:
            path += f"?topic={quote(str(topic))}"
        return [await request("GET", path, None)]

    @mcp.tool(
        name="c8_feedback_list",
        description=(
            "C8 反馈清单查询：只读。不带 feedback_no 时按状态/交付进度/关键字筛选并分页返回反馈清单；"
            "交付进度取 NOT_STARTED / IN_PROGRESS / COMPLETED / RELEASED / ABORTED（未开始 / 进行中 / "
            "已完成 / 已发布 / 已中止），与详情页下游闭环进度同一口径；带 feedback_no 时返回单条详情。"
            "结果含中文摘要 brief 与每条 one_line，可直接向用户转述，不要把整段 JSON 原样丢给用户。"
        ),
    )
    async def c8_feedback_list(feedback_no: str | None = None, status: str | None = None,
                               q: str | None = None, progress: str | None = None,
                               page: int = 1,
                               page_size: int = 20) -> list[str | Image]:
        path = "/commands/c8/feedback" + _query({
            "feedback_no": feedback_no, "status": status, "q": q,
            "progress": progress, "page": page, "page_size": page_size,
        })
        return await with_images(await request("GET", path, None))

    @mcp.tool(
        name="c9_workitem_list",
        description=(
            "C9 需求/BUG 清单查询：只读。不带 item_no 时按类型/状态/关键字/迭代筛选并分页返回清单；"
            "带 item_no 时返回单条详情。结果含中文摘要 brief 与每条 one_line，可直接向用户转述。"
        ),
    )
    async def c9_workitem_list(item_no: str | None = None, type: str | None = None,
                               status: str | None = None, q: str | None = None,
                               iteration_no: str | None = None, page: int = 1,
                               page_size: int = 20) -> list[str | Image]:
        path = "/commands/c9/workitems" + _query({
            "item_no": item_no, "type": type, "status": status, "q": q,
            "iteration_no": iteration_no, "page": page, "page_size": page_size,
        })
        return await with_images(await request("GET", path, None))

    @mcp.tool(
        name="c10_feedback_submit",
        description=(
            "C10 反馈代提交：成员经 Agent 提交问题反馈，落到问题反馈池，来源记为 Agent 与其所属自然人。"
            "提交前必须补齐三要素：user_role（用户是谁）、scenario（什么场景）、expectation（要解决什么）。"
            "有效项目成员的 Agent 均可提交，不检查功能角色；非成员 Agent 会被拒绝。"
            "附件先用 C20 上传拿 image_id/file_id，再传 attachment_ids（兼容 image_ids）；"
            "旧 images=[{filename, content_base64}] 仍兼容。不要把 base64 放进正文。"
        ),
    )
    async def c10_feedback_submit(title: str, description: str, user_role: str, scenario: str,
                                  expectation: str, idempotency_key: str,
                                  contact: str | None = None,
                                  images: list[dict[str, Any]] | None = None,
                                  image_ids: list[str] | None = None,
                                  attachment_ids: list[str] | None = None) -> list[str | Image]:
        return await with_images(await request("POST", "/commands/c10/feedback", {
            "title": title,
            "description": description,
            "user_role": user_role,
            "scenario": scenario,
            "expectation": expectation,
            "contact": contact,
            "images": images,
            "image_ids": image_ids,
            "attachment_ids": attachment_ids,
            "idempotency_key": idempotency_key,
        }))

    @mcp.tool(
        name="c11_workitem_submit",
        description=(
            "C11 需求/BUG 代提交：成员经 Agent 直接新增需求或 BUG 到池子，状态待处理，"
            "来源记为 Agent 与其所属自然人。需 Agent 自身与所属自然人均具备功能角色（含提交者）。"
            "提交前必须补齐三要素：user_role、scenario、expectation；功能域 domain 与验收口径 acceptance "
            "为 Agent 通道必填，缺失返回字段级校验错误（人工页面这两项非必填）。"
            "附件先用 C20 上传拿 image_id/file_id，再传 attachment_ids（兼容 image_ids），规则与 C4 一致。"
            "不要把 base64 放进正文。"
        ),
    )
    async def c11_workitem_submit(
        type: Literal["REQ", "BUG"],
        title: str,
        description: str,
        user_role: str,
        scenario: str,
        expectation: str,
        idempotency_key: str,
        domain: str | None = None,
        acceptance: str | None = None,
        impact: str | None = None,
        severity: str | None = None,
        importance: bool = False,
        urgency: bool = False,
        images: list[dict[str, Any]] | None = None,
        image_ids: list[str] | None = None,
        attachment_ids: list[str] | None = None,
    ) -> list[str | Image]:
        return await with_images(await request("POST", "/commands/c11/workitems", {
            "type": type,
            "title": title,
            "description": description,
            "user_role": user_role,
            "scenario": scenario,
            "expectation": expectation,
            "domain": domain,
            "acceptance": acceptance,
            "impact": impact,
            "severity": severity,
            "importance": importance,
            "urgency": urgency,
            "images": images,
            "image_ids": image_ids,
            "attachment_ids": attachment_ids,
            "idempotency_key": idempotency_key,
        }))

    @mcp.tool(
        name="c12_content_update",
        description=(
            "C12 修改条目内容：以所属自然人身份修改需求、BUG 或反馈的正文与属性。"
            "可改标题、描述、验收口径、类型、功能域、影响面、严重度、重要/紧急度等字段；"
            "非管理员只能改自己创建（含自己 Agent 代提）的内容；需求管理员与项目负责人可改本项目全部内容。"
            "每次修改生成版本，保留初始版本与最近 5 次历史，可回退。"
            "kind 取 REQ / BUG / FEEDBACK；FEEDBACK 支持 contact / environment 字段。"
        ),
    )
    async def c12_content_update(
        kind: Literal["REQ", "BUG", "FEEDBACK"],
        target_no: str,
        changes: dict[str, Any],
        idempotency_key: str,
    ) -> list[str | Image]:
        return await with_images(await request("POST", "/commands/c12", {
            "kind": kind,
            "target_no": target_no,
            "changes": changes,
            "idempotency_key": idempotency_key,
        }))

    @mcp.tool(
        name="c13_notification_list",
        description=(
            "C13 通知查询：读取当前 Agent 本人在本项目的未读通知，返回的条目会自动标为已读；"
            "不影响所属自然人的通知。默认 20 条、单次最多 50 条，可用 before_id 游标向前翻页；"
            "每次自动已读会写入审计摘要，不记录通知正文。"
        ),
    )
    async def c13_notification_list(
        before_id: int | None = None,
        limit: int = 20,
    ) -> list[str | Image]:
        return await with_images(await request(
            "GET", "/commands/c13/notifications" + _query({"before_id": before_id, "limit": limit}), None
        ))

    @mcp.tool(
        name="c14_iteration_design_check",
        description=(
            "C14 迭代条目设计信息完备度检查：只读、无副作用。传入迭代编号，逐条检查用户/场景/期望、"
            "边界条件、验收口径、依赖与影响面四个维度，输出缺口清单、阻断程度"
            "（阻断开发 / 可开发但需兜底 / 无缺口）与补齐建议；不修改条目、不写审计。"
            "detail_level 可选 DETAIL / SUMMARY，缺省 DETAIL。"
        ),
    )
    async def c14_iteration_design_check(iteration_no: str,
                                         detail_level: str | None = None) -> list[str | Image]:
        path = "/commands/c14/design-check" + _query({
            "iteration_no": iteration_no, "detail_level": detail_level,
        })
        return [await request("GET", path, None)]

    @mcp.tool(
        name="c15_iteration_goal_update",
        description=(
            "C15 修改迭代目标描述：与人工侧语义一致。草案与待评审阶段允许迭代创建者、项目负责人、"
            "需求管理员修改；已通过、执行中（含已完成报告草稿但未确认研发完成）仅项目负责人、需求管理员可改，并通知执行主理；"
            "确认研发完成、已发布或已中止后锁定。每次修改写审计并保留目标描述版本；非授权角色返回 FORBIDDEN。"
        ),
    )
    async def c15_iteration_goal_update(iteration_no: str, goal_period: str,
                                        idempotency_key: str) -> list[str | Image]:
        return await with_images(await request("POST", "/commands/c15/goal", {
            "iteration_no": iteration_no,
            "goal_period": goal_period,
            "idempotency_key": idempotency_key,
        }))

    @mcp.tool(
        name="c16_feedback_promote",
        description=(
            "C16 反馈转正：Agent 代所属自然人把指定反馈转为需求（REQ）或 BUG，语义与人工转正一致。"
            "需项目开启 allow_agent_feedback_promote（默认关闭），且 Agent 与所属自然人均具备项目负责人"
            "或需求管理员权限。成功后生成条目、建立与源反馈的关联、反馈置为已转正并记录目标编号。"
            "开关关闭返回 AGENT_FEEDBACK_PROMOTE_DISABLED；已转正返回 FEEDBACK_ALREADY_PROMOTED，"
            "已关闭返回 FEEDBACK_CLOSED；相同 idempotency_key 重放返回首次结果。"
        ),
    )
    async def c16_feedback_promote(
        feedback_no: str,
        type: Literal["REQ", "BUG"],
        domain: str,
        acceptance: str,
        idempotency_key: str,
        title: str | None = None,
        description: str | None = None,
    ) -> list[str | Image]:
        return await with_images(await request("POST", "/commands/c16", {
            "feedback_no": feedback_no,
            "type": type,
            "domain": domain,
            "acceptance": acceptance,
            "title": title,
            "description": description,
            "idempotency_key": idempotency_key,
        }))

    @mcp.tool(
        name="c17_workitem_lifecycle",
        description=(
            "C17 条目生命周期：action=CLOSE 关闭未交付条目（待处理、已排期、执行中未提交报告），reason 可选；"
            "已完成条目、已合并条目与进入验收阶段的条目会被拒绝。item_no 传反馈编号（FB-…）时按反馈结案处理，"
            "reason 必填且只能是非问题/无法复现/重复/提交方撤回；Agent 结案反馈须项目开启 "
            "allow_agent_feedback_close（默认关闭），并传 owner_confirmed=true 与 owner_confirmation_note（所属自然人原话）。"
            "action=REOPEN 由需求管理员/项目负责人重开已关闭条目并写审计。"
            "action=MERGE 把源条目合并到 target_no，一次完成关闭源条目、写入 merged_into、"
            "解除源条目迭代关联，并迁移图片、评估意见与反馈关联；不同条目类型之间也可合并，"
            "源条目保留只读快照且不可再编辑，重复合并返回明确错误且不产生重复数据。"
            "权限均为 Agent + 需求管理员/项目负责人，非授权角色返回 FORBIDDEN 并写审计；"
            "审计动作名依次为 work_item_close / work_item_reopen / work_item_mark_duplicate，"
            "反馈结案记 feedback_close 并以 mode=AGENT_PROXY 区分操作来源。"
        ),
    )
    async def c17_workitem_lifecycle(
        action: Literal["CLOSE", "REOPEN", "MERGE"],
        item_no: str,
        idempotency_key: str,
        target_no: str | None = None,
        reason: str | None = None,
        owner_confirmed: bool = False,
        owner_confirmation_note: str | None = None,
    ) -> list[str | Image]:
        return await with_images(await request("POST", "/commands/c17", {
            "action": action,
            "item_no": item_no,
            "target_no": target_no,
            "reason": reason,
            "owner_confirmed": owner_confirmed,
            "owner_confirmation_note": owner_confirmation_note,
            "idempotency_key": idempotency_key,
        }))

    @mcp.tool(
        name="c18_iteration_item_remove",
        description=(
            "C18 移出迭代：把条目从指定迭代移出并回到待处理。已研发完成/已发布/已中止的迭代禁止移出；"
            "条目已完成不可移出。已提交完成报告或进入验收阶段仍允许移出，但 C18 为 Agent 通道，"
            "移出后强制重交完成报告（report_needs_resubmit=1，确认/发布前须重新 SUBMIT_REPORT）；"
            "人工网页移出只做软提示、不强制重交。草案/待评审由迭代创建者、项目负责人、需求管理员操作；"
            "已通过/执行中仅项目负责人、需求管理员操作，执行主理只能发起移出请求。"
            "执行中移出会记录范围变更并通知执行主理，并写入审计（谁、何时、原因、来源）。"
        ),
    )
    async def c18_iteration_item_remove(
        iteration_no: str,
        item_no: str,
        idempotency_key: str,
        reason: str | None = None,
    ) -> list[str | Image]:
        return await with_images(await request("POST", "/commands/c18", {
            "iteration_no": iteration_no,
            "item_no": item_no,
            "reason": reason,
            "idempotency_key": idempotency_key,
        }))

    @mcp.tool(
        name="c19_iteration_release_version_fix",
        description=(
            "C19 修正发布版本号：对已发布迭代修正或补录发布版本号，须填写原因并完整留痕。"
            "仅项目负责人所属 Agent 可用，且需项目开启 allow_release_version_fix_proxy（默认关闭）；"
            "开启后须传 owner_confirmed=true 与 owner_confirmation_note。"
            "版本号只作为记录字段，不限制格式：仅裁剪首尾空白、要求非空且不超过 100 字符，"
            "同项目内按字符串相等唯一；"
            "允许原值为空的历史迭代补录，但不允许修正为空。"
            "审计保留原值、新值、操作者、所属自然人、时间、授权方式与原因，并追加到迭代时间线。"
        ),
    )
    async def c19_iteration_release_version_fix(
        iteration_no: str,
        release_version: str,
        reason: str,
        idempotency_key: str,
        owner_confirmed: bool = False,
        owner_confirmation_note: str | None = None,
    ) -> list[str | Image]:
        return await with_images(await request("POST", "/commands/c19/release-version", {
            "iteration_no": iteration_no,
            "release_version": release_version,
            "reason": reason,
            "owner_confirmed": owner_confirmed,
            "owner_confirmation_note": owner_confirmation_note,
            "idempotency_key": idempotency_key,
        }))

    @mcp.tool(
        name="c20_image_upload",
        description=(
            "C20 附件上传：先把图片或文件上传到暂存归属，返回 image_id / file_id；"
            "再在 C10/C11/C4 传 attachment_ids（兼容 image_ids）引用。"
            "图片单张 ≤10MB，文件单个 ≤50MB；同一对象最多 6 个附件（图片与文件合计）。"
            "允许类型：jpg/jpeg/png/webp/gif、pdf、doc/docx、xls/xlsx、ppt/pptx、txt/log/md/csv/json、zip、mp4/webm；"
            "禁止 exe/bat/cmd/sh/ps1/js/html/svg 等可执行与脚本类。"
            "正文插图用 ![说明](itera://image/<image_id>)；不要把 base64 放进正文描述。"
        ),
    )
    async def c20_image_upload(
        filename: str,
        content_base64: str,
        idempotency_key: str,
    ) -> list[str | Image]:
        return await with_images(await request("POST", "/commands/c20", {
            "filename": filename,
            "content_base64": content_base64,
            "idempotency_key": idempotency_key,
        }))

    return mcp


def _stdio_request() -> RequestFn:
    base_url = os.environ.get("ITERA_SERVER_URL", "http://127.0.0.1:8000").rstrip("/")
    token = os.environ.get("ITERA_AGENT_TOKEN", "")

    async def request(method: str, path: str, payload: dict | None) -> str:
        return await http_request(method, path, payload, base_url=base_url, token=token)

    return request


if __name__ == "__main__":
    build_server(_stdio_request()).run()
