"""itera MCP 薄适配层。

只做协议转换：把八条 Agent 命令映射成八个 MCP 工具，透传凭证到 HTTP 内核。
不承载业务规则、不直连数据库、不缓存、不重试、不二次鉴权、不另记审计。

本文件同时被两种运行方式复用：
- 本地 stdio：`python mcp_adapter/server.py`，通过环境变量读取地址与 token；
- 服务端远程：`backend/app/mcp_remote.py` 调用 `build_server()`，凭证来自请求头。
"""

from __future__ import annotations

import json
import os
from typing import Any, Awaitable, Callable, Literal
from urllib.parse import quote

import anyio
import httpx
from mcp.server.mcpserver import Image, MCPServer
from mcp.server.mcpserver.exceptions import ToolError

__version__ = "1.4.0"

RequestFn = Callable[[str, str, dict | None], Awaitable[str]]
# 本机缩略图读取器：入参是结果里的图片对象，返回 JPEG 字节；返回 None 表示读取失败。
ThumbLoader = Callable[[dict], bytes | None]

TIMEOUT = float(os.environ.get("ITERA_TIMEOUT", "120"))
MAX_IMAGE_BLOCKS = 3

INSTRUCTIONS = (
    "itera 的八条 Agent 命令工具。凭证由调用方透传，工具本身不做鉴权、不缓存、不重试；"
    "业务规则与审计均由 itera 内核负责。"
)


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
    """注册八个工具并返回 MCPServer；request 负责把调用送到业务内核。"""
    mcp = MCPServer(
        name="itera",
        title="itera 智能迭代系统",
        version=__version__,
        instructions=INSTRUCTIONS,
    )

    async def with_images(text: str) -> list[str | Image]:
        return await _with_images(text, thumb_loader)

    @mcp.tool(name="c1_feedback_evaluate", description="C1 反馈池评估：对问题反馈池中的反馈写入评估结论。")
    async def c1_feedback_evaluate(items: list[dict[str, Any]], idempotency_key: str) -> list[str | Image]:
        return await with_images(await request("POST", "/commands/c1", {"items": items, "idempotency_key": idempotency_key}))

    @mcp.tool(
        name="c2_workitem_evaluate",
        description="C2 需求池评估：对需求/BUG 池中的条目写入评估结论。该池同时包含需求与 BUG 两类条目。",
    )
    async def c2_workitem_evaluate(items: list[dict[str, Any]], idempotency_key: str) -> list[str | Image]:
        return await with_images(await request("POST", "/commands/c2", {"items": items, "idempotency_key": idempotency_key}))

    @mcp.tool(name="c3_iteration_create", description="C3 创建迭代：从需求/BUG 池组成草案，返回条目与未入选理由。")
    async def c3_iteration_create(goal_period: str | None = None, item_nos: list[str] | None = None,
                                  deferred: list[dict[str, Any]] | None = None,
                                  idempotency_key: str = "") -> list[str | Image]:
        return await with_images(await request("POST", "/commands/c3", {
            "goal_period": goal_period,
            "item_nos": item_nos,
            "deferred": deferred,
            "idempotency_key": idempotency_key,
        }))

    @mcp.tool(
        name="c4_iteration_execute",
        description=(
            "C4 执行迭代：action=LIST 列出未闭环迭代；TAKE 接取指定迭代；PACK 重新获取任务包（可带 since 增量）；"
            "COMPLETE 上报研发完成并提交完整 Markdown 完成报告与更新说明；"
            "报告用 report_markdown 传入，旧字段 completion_report 仍兼容；"
            "images 可传 [{filename, content_base64}] 作为完成报告图片。"
        ),
    )
    async def c4_iteration_execute(
        action: Literal["LIST", "TAKE", "PACK", "COMPLETE"],
        iteration_no: str | None = None,
        since: str | None = None,
        report_markdown: str | None = None,
        completion_report: dict[str, Any] | str | None = None,
        release_note: dict[str, Any] | str | None = None,
        images: list[dict[str, Any]] | None = None,
        idempotency_key: str = "",
    ) -> list[str | Image]:
        if action == "LIST":
            return await with_images(await request("GET", "/commands/c4/iterations", None))
        if not iteration_no:
            raise ToolError(json.dumps({"code": "MISSING_ITERATION_NO",
                                        "message": "action 为 TAKE/PACK/COMPLETE 时必须提供 iteration_no"},
                                       ensure_ascii=False))
        payload: dict[str, Any] = {"iteration_no": iteration_no, "idempotency_key": idempotency_key}
        path = {"TAKE": "/commands/c4/take", "PACK": "/commands/c4/pack", "COMPLETE": "/commands/c4/complete"}[action]
        if action == "PACK":
            payload["since"] = since
        if action == "COMPLETE":
            if report_markdown is not None:
                payload["report_markdown"] = report_markdown
            payload["completion_report"] = completion_report
            payload["release_note"] = release_note
            payload["images"] = images
        return await with_images(await request("POST", path, payload))

    @mcp.tool(
        name="c5_iteration_item_submit",
        description=(
            "C5 迭代条目登记：由 Agent 把与所属人对话中提到的 BUG 或需求变更登记为当前迭代条目。"
            "仅在迭代处于执行中且调用者是本迭代执行主理时可用，来源记为 Agent 与其所属自然人。"
            "images 可传 [{filename, content_base64}] 随条目上传截图，单条最多 6 张、单张 ≤10MB。"
        ),
    )
    async def c5_iteration_item_submit(
        iteration_no: str,
        type: Literal["REQ", "BUG"],
        title: str,
        description: str,
        idempotency_key: str,
        domain: str | None = None,
        acceptance: str | None = None,
        impact: str | None = None,
        severity: str | None = None,
        importance: bool = False,
        urgency: bool = False,
        prereq_note: str | None = None,
        conversation_summary: str | None = None,
        images: list[dict[str, Any]] | None = None,
    ) -> list[str | Image]:
        return await with_images(await request("POST", "/commands/c5", {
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
            "images": images,
            "idempotency_key": idempotency_key,
        }))

    @mcp.tool(
        name="c6_iteration_progress_update",
        description="C6 更新进展说明：覆盖本迭代的一句话进展，返回被覆盖的上一句；不改阶段与状态。",
    )
    async def c6_iteration_progress_update(iteration_no: str, progress: str, idempotency_key: str,
                                           expected_updated_at: str | None = None) -> list[str | Image]:
        return await with_images(await request("POST", "/commands/c6", {
            "iteration_no": iteration_no,
            "progress": progress,
            "expected_updated_at": expected_updated_at,
            "idempotency_key": idempotency_key,
        }))

    @mcp.tool(
        name="c7_memory_propose",
        description=(
            "C7 记忆提案：沉淀项目记忆。kind=lesson/context 提交后立即生效；"
            "kind=constraint/rule 进入待确认，由项目负责人确认后生效。可用 supersedes 取代旧记忆。"
        ),
    )
    async def c7_memory_propose(
        kind: Literal["constraint", "rule", "lesson", "context"],
        content: str,
        idempotency_key: str,
        tags: list[str] | None = None,
        source_iteration: str | None = None,
        source_item: str | None = None,
        supersedes: str | None = None,
    ) -> list[str | Image]:
        return await with_images(await request("POST", "/commands/c7", {
            "kind": kind,
            "content": content,
            "tags": tags,
            "source_iteration": source_iteration,
            "source_item": source_item,
            "supersedes": supersedes,
            "idempotency_key": idempotency_key,
        }))

    @mcp.tool(
        name="c8_usage_guide",
        description=(
            "C8 使用教程：只读、无副作用。返回 itera 的使用教程（命令清单、典型流程、排查说明），"
            "并回显当前身份与环境：服务器版本、Agent 标识与名称、所属自然人、当前项目、可用工具数、文档版本。"
            "topic 可选 接入/命令/流程/排查；缺省返回使用教程全文。该命令同时用于验证接入是否连通。"
        ),
    )
    async def c8_usage_guide(topic: str | None = None) -> list[str | Image]:
        path = "/commands/c8"
        if topic:
            path += f"?topic={quote(str(topic))}"
        return [await request("GET", path, None)]

    return mcp


def _stdio_request() -> RequestFn:
    base_url = os.environ.get("ITERA_SERVER_URL", "http://127.0.0.1:8000").rstrip("/")
    token = os.environ.get("ITERA_AGENT_TOKEN", "")

    async def request(method: str, path: str, payload: dict | None) -> str:
        return await http_request(method, path, payload, base_url=base_url, token=token)

    return request


if __name__ == "__main__":
    build_server(_stdio_request()).run()
