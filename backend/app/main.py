"""FastAPI 应用入口：挂载 API、页面静态资源与上传文件。"""

from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from starlette.routing import Route

from .common import ApiError, utcnow
from .config import APP_VERSION, FRONTEND_DIR, PUBLIC_URL, PUBLIC_URL_ISSUE
from .database import init_db
from .mcp_remote import MCP_PATH, mcp_asgi_app, mcp_lifespan
from .routers import commands, core, images, iterations, memory, pools, public

init_db()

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


@app.get("/api/health")
def health():
    return {"ok": True, "data": {"status": "ok", "time": utcnow(), "service": "itera"}}


app.include_router(core.router)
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
