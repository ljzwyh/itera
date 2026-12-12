"""FastAPI 应用入口：挂载 API、页面静态资源与上传文件。"""

from __future__ import annotations

import json
import logging
import re
import sqlite3
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.routing import Route

from .common import ApiError, utcnow
from .config import APP_VERSION, FRONTEND_DIR, PUBLIC_URL, PUBLIC_URL_ISSUE
from .database import connect, init_db, session
from .mcp_remote import MCP_PATH, mcp_asgi_app, mcp_lifespan
from .routers import commands, core, images, iterations, memory, pools, public, system
from .services.system import bootstrap_super_admin, has_migration_report, run_account_model_migration

init_db()


def _bootstrap_system() -> None:
    """启动时创建超管并完成一次存量账号迁移；均幂等，失败不阻断服务启动。"""
    logger = logging.getLogger("itera")
    try:
        with session() as conn:
            result = bootstrap_super_admin(conn)
            if result["status"] in ("created", "promoted"):
                logger.warning("系统超管已初始化：%s / %s（默认密码，请登录后尽快修改）",
                               result["username"], result["default_password"])
            else:
                logger.info("系统超管已就绪：%s（密码以数据库为准，不会被重启覆盖）", result["username"])
            if not has_migration_report(conn):
                report = run_account_model_migration(conn)
                logger.info("存量账号迁移完成：状态 %s，项目 %s 个，例外 %s 条",
                            report["status"], report["summary"]["projects_total"],
                            len(report["summary"]["exceptions"]))
    except Exception:  # noqa: BLE001 - 初始化失败不阻断服务，错误留日志排查
        logger.exception("系统初始化失败，请检查数据库与环境变量")
    try:
        from .services.images import cleanup_expired_draft_images

        with session() as conn:
            cleaned = cleanup_expired_draft_images(conn)
        if cleaned["removed"]:
            logger.info("启动清理过期暂存图片：%s 张", cleaned["removed"])
    except Exception:  # noqa: BLE001 - 清理失败不影响服务启动
        logger.exception("启动清理暂存图片失败，已跳过")


_bootstrap_system()

if PUBLIC_URL_ISSUE:
    logging.getLogger("itera").warning("对外基址（ITERA_PUBLIC_URL=%s）：%s", PUBLIC_URL, PUBLIC_URL_ISSUE)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    async with mcp_lifespan():
        yield


app = FastAPI(title="itera 智能迭代系统", version=APP_VERSION, docs_url="/api/docs",
              openapi_url="/api/openapi.json", lifespan=lifespan)


@app.exception_handler(ApiError)
async def api_error_handler(request: Request, exc: ApiError):
    return JSONResponse(
        status_code=exc.status,
        content={"ok": False, "error": {"code": exc.code, "message": exc.message, "details": exc.details}},
    )


@app.exception_handler(RequestValidationError)
async def validation_handler(request: Request, exc: RequestValidationError):
    return JSONResponse(
        status_code=400,
        content={"ok": False, "error": {"code": "INVALID_REQUEST", "message": "请求参数不合法",
                                        "details": exc.errors()}},
    )


# 自然人接口对 Agent 凭据的合理例外：登录、公开入口、健康检查与文档。
AGENT_API_EXEMPT_PREFIXES = ("/api/auth/login", "/api/auth/logout", "/api/public/",
                             "/api/health", "/api/docs", "/api/openapi.json")


def _looks_like_agent_token(token: str) -> bool:
    """Agent 凭据形如 client_id.secret，且不是自然人会话 token。"""
    return "." in token and not token.startswith("sess_")


def _denied_agent_audit(request: Request, token: str) -> None:
    """记录 Agent 尝试调用自然人写接口的拒绝留痕；独立连接写入，不受请求事务回滚影响。"""
    client_id = token.split(".", 1)[0] if "." in token else ""
    if not client_id:
        return
    path = request.url.path
    try:
        conn: sqlite3.Connection = connect()
        try:
            member = conn.execute(
                "SELECT id, project_id, name FROM members WHERE client_id = ? AND kind = 'agent'",
                (client_id,),
            ).fetchone()
            if not member:
                return
            project_id = int(member["project_id"])
            project = conn.execute("SELECT project_key FROM projects WHERE id = ?", (project_id,)).fetchone()
            project_key = project["project_key"] if project else ""
            object_id = path
            object_type = "api"
            match = re.match(r"^/api/projects/([^/]+)", path)
            if match and project_key and match.group(1) == project_key:
                object_type = "project_api"
            else:
                for pattern, table, column, kind in (
                    (r"^/api/iterations/([^/]+)", "iterations", "iteration_no", "iteration_api"),
                    (r"^/api/work-items/([^/]+)", "work_items", "item_no", "work_item_api"),
                    (r"^/api/feedback/([^/]+)", "feedback", "feedback_no", "feedback_api"),
                    (r"^/api/memories/([^/]+)", "project_memories", "memory_no", "memory_api"),
                ):
                    found = re.match(pattern, path)
                    if not found:
                        continue
                    row = conn.execute(
                        f"SELECT project_id FROM {table} WHERE {column} = ?", (found.group(1),)
                    ).fetchone()
                    if row:
                        project_id = int(row["project_id"])
                        object_type = kind
                        object_id = found.group(1)
                    break
            as_json = json.dumps({
                "method": request.method,
                "path": path,
                "code": "AGENT_CREDENTIAL_NOT_ALLOWED",
                "result": "denied",
                "agent": member["name"],
            }, ensure_ascii=False)
            conn.execute(
                "INSERT INTO audit_logs(project_id, actor_member_id, actor_account_id, actor_name, action, "
                "object_type, object_id, before_value, after_value, created_at) "
                "VALUES(?,?,?,?,?,?,?,?,?,?)",
                (project_id, int(member["id"]), None, member["name"], "agent_api_denied",
                 object_type, str(object_id), None, as_json, utcnow()),
            )
            conn.commit()
        finally:
            conn.close()
    except Exception:  # noqa: BLE001 - 审计失败不影响拒绝响应
        logging.getLogger("itera").exception("写入 Agent 拒绝审计失败")


@app.middleware("http")
async def reject_agent_credentials_on_natural_api(request: Request, call_next):
    """统一边界：Agent 凭据只能走命令接口与 MCP，/api 写接口一律返回专门错误码。"""
    path = request.url.path
    if request.method in {"POST", "PUT", "PATCH", "DELETE"} and path.startswith("/api/"):
        if not path.startswith(AGENT_API_EXEMPT_PREFIXES):
            authorization = request.headers.get("authorization") or ""
            if authorization.lower().startswith("bearer "):
                token = authorization[7:].strip()
                if _looks_like_agent_token(token):
                    _denied_agent_audit(request, token)
                    return JSONResponse(
                        status_code=403,
                        content={"ok": False, "error": {
                            "code": "AGENT_CREDENTIAL_NOT_ALLOWED",
                            "message": "Agent 凭据不能调用自然人接口，请使用 C1–C20 命令接口或 MCP",
                            "details": {"use": ["C1–C20", "/commands/*", "/mcp"]},
                        }},
                    )
    return await call_next(request)


@app.get("/api/health")
def health():
    # 版本号随健康检查下发，前端据此展示，不依赖前端硬编码。
    return {"ok": True, "data": {"status": "ok", "time": utcnow(), "service": "itera", "version": APP_VERSION}}


app.include_router(core.router)
app.include_router(system.router)
app.include_router(pools.router)
app.include_router(iterations.router)
app.include_router(memory.router)
app.include_router(commands.router)
app.include_router(public.router)
app.include_router(images.router)

# 远程 MCP 端点：单一路径，Streamable HTTP；协议层在 mcp_remote 中做鉴权与转发。
app.router.routes.append(Route(MCP_PATH, endpoint=mcp_asgi_app))

app.mount("/assets", StaticFiles(directory=FRONTEND_DIR / "assets"), name="assets")


@app.get("/")
def index():
    return FileResponse(FRONTEND_DIR / "index.html", headers={"Cache-Control": "no-cache"})
