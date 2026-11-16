"""itera 远程 MCP 端点（Streamable HTTP）。

- 路径：`/mcp`，传输：Streamable HTTP（无状态，每个请求独立传输）。
- 认证：请求头 `Authorization: Bearer <client_id>.<secret>`，与 Agent 命令接口同一套凭证。
- 协议层只做工具调用转发：复用 `mcp_adapter.server.build_server`，工具内部仍然调用
  itera 的 `/commands/*` 业务接口，权限、规则与审计全部由内核负责，不直连数据库。
"""

from __future__ import annotations

import contextlib
import json
import os
import sys
import time
from contextvars import ContextVar
from typing import AsyncIterator

import anyio
from mcp.server.streamable_http_manager import StreamableHTTPASGIApp
from mcp.server.transport_security import TransportSecuritySettings
from starlette.types import ASGIApp, Receive, Scope, Send

from .auth import resolve_principal
from .common import ApiError
from .config import HOST, PORT, REPO_ROOT
from .database import connect
from .services import images as image_service

if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from mcp_adapter.server import build_server, http_request  # noqa: E402

MCP_PATH = "/mcp"
MCP_TRANSPORT = "streamable-http"

INTERNAL_URL = (os.environ.get("ITERA_INTERNAL_URL")
                or f"http://{'127.0.0.1' if HOST in ('0.0.0.0', '::') else HOST}:{PORT}")

_agent_token: ContextVar[str] = ContextVar("itera_mcp_agent_token", default="")


async def _remote_request(method: str, path: str, payload: dict | None) -> str:
    token = _agent_token.get()
    if not token:
        raise RuntimeError("缺少 Agent 凭证")
    return await http_request(method, path, payload, base_url=INTERNAL_URL, token=token)


def _load_thumb(image: dict) -> bytes | None:
    """直接从本机存储读取缩略图，供 MCP 图片内容块使用。

    不走 HTTP 回源，因此不依赖 PUBLIC_URL、localhost 或容器网络名；同时按 Agent 所属项目校验，
    避免跨项目读取图片。刚在同一个命令里写入的图片可能尚未提交（内核在响应后才提交事务），
    这里用新的连接做短暂重试，直到读到已提交的数据。
    """
    image_id = str(image.get("id") or "")
    token = _agent_token.get()
    if not image_id or not token:
        return None
    deadline = time.monotonic() + 1.0
    while True:
        conn = connect()
        try:
            principal = resolve_principal(conn, token, None)
            row = image_service.get_image(conn, image_id)
            if int(row["project_id"]) != principal.project_id:
                return None
            return image_service.image_path(conn, row, thumb=True).read_bytes()
        except ApiError as exc:
            # 仅对“尚未提交/刚删除”的图片重试；其余错误直接放弃。
            if exc.code != "IMAGE_NOT_FOUND" or time.monotonic() >= deadline:
                return None
            time.sleep(0.05)
        except Exception:
            return None
        finally:
            conn.close()


_server = build_server(_remote_request, thumb_loader=_load_thumb)

# 先构建一次，让 SDK 创建并记住 session manager；随后直接复用它做单一 /mcp 路由。
_server.streamable_http_app(
    streamable_http_path="/",
    stateless_http=True,
    transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=False),
    host=HOST,
)
session_manager = _server.session_manager
_handler = StreamableHTTPASGIApp(session_manager)


async def _unauthorized(send: Send, message: str):
    body = json.dumps({"ok": False, "error": {"code": "UNAUTHENTICATED", "message": message}},
                      ensure_ascii=False).encode()
    await send({
        "type": "http.response.start",
        "status": 401,
        "headers": [
            (b"content-type", b"application/json; charset=utf-8"),
            (b"www-authenticate", b'Bearer realm="itera-mcp"'),
            (b"content-length", str(len(body)).encode()),
        ],
    })
    await send({"type": "http.response.body", "body": body})


def _validate_agent(token: str) -> None:
    conn = connect()
    try:
        principal = resolve_principal(conn, token, None)
        if not principal.is_agent:
            raise ApiError("UNAUTHENTICATED", "MCP 端点仅接受 Agent 凭据", 401)
    finally:
        conn.close()


class AgentAuthMiddleware:
    """校验每个 MCP HTTP 请求的 Agent 凭证，并把 token 放进当前请求上下文。"""

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = {key.decode("latin-1").lower(): value.decode("latin-1") for key, value in scope["headers"]}
        authorization = headers.get("authorization", "")
        if not authorization.lower().startswith("bearer "):
            await _unauthorized(send, "缺少 Bearer 凭据")
            return
        token = authorization[7:].strip()
        try:
            await anyio.to_thread.run_sync(_validate_agent, token)
        except ApiError as exc:
            await _unauthorized(send, exc.message)
            return
        except Exception:
            await _unauthorized(send, "Agent 凭证校验失败")
            return
        reset = _agent_token.set(token)
        try:
            await self.app(scope, receive, send)
        finally:
            _agent_token.reset(reset)


mcp_asgi_app = AgentAuthMiddleware(_handler)


@contextlib.asynccontextmanager
async def mcp_lifespan() -> AsyncIterator[None]:
    """FastAPI 启动时拉起 Streamable HTTP 的会话任务组。"""
    async with session_manager.run():
        yield
