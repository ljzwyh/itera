"""对外反馈入口：客户无需登录，只提交问题与截图。"""

from __future__ import annotations

import hashlib
import hmac
import html
import json
import re
import secrets
import sqlite3
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, Request
from fastapi.responses import FileResponse, HTMLResponse, Response

from ..common import ApiError, dump_json, utcnow
from ..config import DOCS_DIR, FRONTEND_DIR, MAX_FILE_BYTES, MAX_IMAGE_BYTES, MAX_IMAGES_PER_OWNER
from ..database import get_db
from ..presenters import feedback_row
from ..services import agent_docs
from ..services import images as image_service
from ..services import pools
from ..store import get_feedback

router = APIRouter()


@router.get("/api/agent-guide")
def agent_guide():
    """Agent 接入三页正文；页面渲染与 Markdown 下载共用同一份内容。"""
    package = agent_docs.local_package()
    pages = agent_docs.all_pages()
    onboarding = pages[0]
    return _ok({
        # 兼容旧字段：默认仍指向接入教程。
        "markdown": onboarding["markdown"],
        "filename": onboarding["filename"],
        "download_path": onboarding["download_path"],
        "pages": pages,
        "commands": agent_docs.command_page(),
        "doc_version": agent_docs.AGENT_DOC_VERSION,
        "mcp_template_path": f"/docs/{agent_docs.MCP_TEMPLATE_FILE.name}",
        "mcp_template_filename": agent_docs.MCP_TEMPLATE_FILE.name,
        "remote": {
            "endpoint_path": "/mcp",
            "transport": "streamable-http",
            "template_path": f"/docs/{agent_docs.MCP_TEMPLATE_FILE.name}",
            "template_filename": agent_docs.MCP_TEMPLATE_FILE.name,
        },
        "local": {
            "version": package["version"],
            "server_sha256": package["server_sha256"],
            "server_download_path": "/docs/mcp-adapter/server.py",
            "server_filename": "server.py",
            "package_path": "/docs/mcp-adapter.zip",
            "package_filename": package["package_filename"],
            "package_sha256": package["package_sha256"],
            "files": package["files"],
        },
    })


def _markdown_download(doc_id: str, filename: str) -> Response:
    path = DOCS_DIR / filename
    if not path.exists():
        raise ApiError("GUIDE_NOT_FOUND", "Agent 文档缺失", 404)
    return Response(
        agent_docs.render_doc(doc_id),
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@router.get("/docs/agent-onboarding.md")
def download_agent_onboarding():
    return _markdown_download("onboarding", "agent-onboarding.md")


@router.get("/docs/agent-usage.md")
def download_agent_usage():
    return _markdown_download("usage", "agent-usage.md")


@router.get("/docs/agent-troubleshooting.md")
def download_agent_troubleshooting():
    return _markdown_download("troubleshooting", "agent-troubleshooting.md")


@router.get("/docs/agent-commands.md")
def download_agent_commands():
    return _markdown_download("commands", "agent-commands.md")


@router.get("/docs/mcp_config.example.json")
def download_mcp_template():
    """通用 MCP 配置模板（云端接入），任何成员可下载。"""
    if not agent_docs.MCP_TEMPLATE_FILE.exists():
        raise ApiError("TEMPLATE_NOT_FOUND", "MCP 配置模板缺失", 404)
    return FileResponse(agent_docs.MCP_TEMPLATE_FILE, media_type="application/json; charset=utf-8",
                        filename="mcp_config.example.json")


@router.get("/docs/mcp_config.local.example.json")
def download_mcp_local_template():
    """本地 stdio 模式配置模板。"""
    if not agent_docs.MCP_LOCAL_TEMPLATE_FILE.exists():
        raise ApiError("TEMPLATE_NOT_FOUND", "本地 MCP 配置模板缺失", 404)
    return FileResponse(agent_docs.MCP_LOCAL_TEMPLATE_FILE, media_type="application/json; charset=utf-8",
                        filename="mcp_config.local.example.json")


@router.get("/docs/mcp-adapter/server.py")
def download_mcp_server():
    """单文件下载本地适配层脚本。"""
    if not agent_docs.MCP_SERVER_FILE.exists():
        raise ApiError("SERVER_NOT_FOUND", "MCP 本地适配器缺失", 404)
    return FileResponse(agent_docs.MCP_SERVER_FILE, media_type="text/x-python; charset=utf-8",
                        filename="server.py")


@router.get("/docs/mcp-adapter.zip")
def download_mcp_package():
    """本地适配器打包下载：脚本、依赖清单、配置模板与部署说明。"""
    package = agent_docs.local_package()
    return Response(
        package["package_bytes"],
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{package["package_filename"]}"'},
    )


def _ok(data):
    return {"ok": True, "data": data}


def _archived_page(project: sqlite3.Row) -> HTMLResponse:
    """归档项目的公开入口返回 410，并用页面文案说明原因。"""
    name = html.escape(str(project["name"]))
    return HTMLResponse(
        "<!doctype html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\">"
        "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\"><title>项目已归档</title>"
        "<style>body{font-family:system-ui,-apple-system,sans-serif;background:#f6f7f9;color:#1f2328;"
        "display:flex;align-items:center;justify-content:center;min-height:100vh;margin:0}"
        "main{max-width:420px;padding:32px;text-align:center}h1{font-size:20px;margin:0 0 12px}"
        "p{color:#57606a;line-height:1.7;margin:0}</style></head><body><main>"
        f"<h1>项目已归档</h1><p>「{name}」已归档，反馈入口已关闭。如需继续反馈，请联系项目成员。</p>"
        "</main></body></html>",
        status_code=410,
    )


def _require_active_project(project: sqlite3.Row) -> None:
    if project["status"] == "ARCHIVED":
        raise ApiError("PROJECT_ARCHIVED", "项目已归档，反馈入口已关闭", 410)


@router.get("/f/{project_key}")
@router.get("/feedback/{project_key}")
def public_feedback_page(project_key: str, conn: sqlite3.Connection = Depends(get_db)):
    project = conn.execute("SELECT * FROM projects WHERE project_key = ?", (project_key,)).fetchone()
    if not project:
        raise ApiError("PROJECT_NOT_FOUND", "反馈入口不存在", 404)
    if project["status"] == "ARCHIVED":
        return _archived_page(project)
    return FileResponse(FRONTEND_DIR / "public-feedback.html")


@router.get("/api/public/projects/{project_key}")
def public_project(project_key: str, conn: sqlite3.Connection = Depends(get_db)):
    project = conn.execute("SELECT * FROM projects WHERE project_key = ?", (project_key,)).fetchone()
    if not project:
        raise ApiError("PROJECT_NOT_FOUND", "反馈入口不存在", 404)
    _require_active_project(project)
    return _ok({
        "project_key": project["project_key"],
        "name": project["name"],
        "allow_public_attachment_upload": bool(project["allow_public_attachment_upload"]),
        "attachment_limits": _public_attachment_limits(),
    })


def _public_attachment_limits() -> dict:
    return {
        "max_attachments": MAX_IMAGES_PER_OWNER,
        "max_image_bytes": MAX_IMAGE_BYTES,
        "max_file_bytes": MAX_FILE_BYTES,
        "allowed_images": ["jpg", "jpeg", "png", "webp", "gif"],
        "allowed_files": sorted(image_service.FILE_RULES),
    }


def _public_upload_owner(token: str) -> str:
    return f"public:{token}"


def _validate_upload_token(raw: str) -> str:
    token = str(raw or "").strip()
    if not token:
        return secrets.token_hex(16)
    if not re.fullmatch(r"[A-Za-z0-9]{8,64}", token):
        raise ApiError("INVALID_UPLOAD_TOKEN", "上传令牌不合法", 400)
    return token


@router.post("/api/public/f/{project_key}/attachments")
@router.post("/api/public/feedback/{project_key}/attachments")
async def public_upload_attachment(project_key: str, request: Request,
                                   conn: sqlite3.Connection = Depends(get_db)):
    """公开反馈页的匿名附件上传：仅当项目开启 allow_public_attachment_upload 时可用。

    上传落 draft 暂存，owner_no 绑定本次上传令牌；提交反馈时必须带回同一令牌，
    正文引用只会挂载该令牌名下的暂存附件，避免匿名用户互相占用附件。
    """
    project = conn.execute("SELECT * FROM projects WHERE project_key = ?", (project_key,)).fetchone()
    if not project:
        raise ApiError("PROJECT_NOT_FOUND", "反馈入口不存在", 404)
    _require_active_project(project)
    if not project["allow_public_attachment_upload"]:
        raise ApiError("PUBLIC_UPLOAD_DISABLED", "该项目未开启公开反馈附件上传", 403,
                       {"setting": "allow_public_attachment_upload"})
    try:
        payload = json.loads(await request.body() or b"{}")
    except ValueError as exc:
        raise ApiError("INVALID_JSON", "请求体不是合法 JSON", 400) from exc
    token = _validate_upload_token(payload.get("upload_token"))
    owner_no = _public_upload_owner(token)
    count = conn.execute(
        "SELECT COUNT(*) AS n FROM images WHERE project_id = ? AND owner_type = ? AND owner_no = ? "
        "AND deleted_at IS NULL",
        (project["id"], image_service.STAGING_OWNER_TYPE, owner_no),
    ).fetchone()["n"]
    if count >= MAX_IMAGES_PER_OWNER:
        raise ApiError("TOO_MANY_IMAGES", f"单条最多 {MAX_IMAGES_PER_OWNER} 个附件", 400,
                       {"max_images": MAX_IMAGES_PER_OWNER, "max_attachments": MAX_IMAGES_PER_OWNER})
    attachment = image_service.add_image(
        conn, project["id"], image_service.STAGING_OWNER_TYPE, owner_no,
        str(payload.get("filename") or ""), str(payload.get("content_base64") or ""),
        None, allow_draft=True,
    )
    return _ok({"upload_token": token, "attachment": attachment,
                "limits": _public_attachment_limits()})


def _save_screenshots(feedback_no: str, files: list[dict], project_id: int,
                      conn: sqlite3.Connection) -> list[str]:
    """公开反馈的旧版截图字段随提交动作落库，不开放单独的列表浏览。"""
    if not isinstance(files, list):
        return []
    if len(files) > MAX_IMAGES_PER_OWNER:
        raise ApiError("TOO_MANY_IMAGES", f"附件最多 {MAX_IMAGES_PER_OWNER} 个", 400)
    saved: list[str] = []
    for entry in files:
        if not isinstance(entry, dict):
            continue
        image = image_service.add_image(
            conn, project_id, "feedback", feedback_no,
            str(entry.get("filename") or ""), str(entry.get("content_base64") or ""),
        )
        saved.append(image["original_url"])
    return saved


@router.post("/api/public/f/{project_key}")
@router.post("/api/public/feedback/{project_key}")
async def submit_feedback(project_key: str, request: Request, conn: sqlite3.Connection = Depends(get_db)):
    project = conn.execute("SELECT * FROM projects WHERE project_key = ?", (project_key,)).fetchone()
    if not project:
        raise ApiError("PROJECT_NOT_FOUND", "反馈入口不存在", 404)
    _require_active_project(project)
    raw = await request.body()
    if project["feedback_secret"]:
        signature = request.headers.get("X-Feedback-Signature", "")
        expected = hmac.new(project["feedback_secret"].encode(), raw, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(signature, expected):
            raise ApiError("SIGNATURE_INVALID", "反馈签名校验失败", 401)
    try:
        payload = json.loads(raw or b"{}")
    except ValueError as exc:
        raise ApiError("INVALID_JSON", "请求体不是合法 JSON", 400) from exc

    title = str(payload.get("title") or "").strip()
    description = str(payload.get("description") or "").strip()
    if not title or not description:
        raise ApiError("MISSING_FIELDS", "标题与描述必填", 400)
    screenshots = payload.get("screenshots") or []
    upload_token = str(payload.get("upload_token") or "").strip()
    attachment_ids = payload.get("attachment_ids") or []
    if (screenshots or upload_token or attachment_ids) and not project["allow_public_attachment_upload"]:
        raise ApiError("PUBLIC_UPLOAD_DISABLED", "该项目未开启公开反馈附件上传", 403,
                       {"setting": "allow_public_attachment_upload"})
    fingerprint = hashlib.sha256(f"{title}\n{description}".encode()).hexdigest()
    cutoff = (datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat(timespec="seconds")
    duplicate = conn.execute(
        "SELECT * FROM feedbacks WHERE project_id = ? AND fingerprint = ? AND created_at >= ? "
        "ORDER BY id DESC LIMIT 1",
        (project["id"], fingerprint, cutoff),
    ).fetchone()
    if duplicate:
        data = feedback_row(conn, duplicate, with_evaluations=False)
        data["deduplicated"] = True
        return _ok(data)

    feedback = pools.create_feedback(conn, project, payload, source="PUBLIC", fingerprint=fingerprint)
    staged_owner_no = _public_upload_owner(_validate_upload_token(upload_token)) if upload_token else None
    image_service.attach_content_attachments(
        conn, project["id"], "feedback", feedback["feedback_no"], [description],
        actor_member_id=None, staged_owner_no=staged_owner_no, explicit_ids=attachment_ids,
    )
    saved = _save_screenshots(feedback["feedback_no"], screenshots, project["id"], conn)
    attachments = image_service.images_for(conn, project["id"], "feedback", feedback["feedback_no"])
    screenshots_json = saved or [item["original_url"] for item in attachments]
    if screenshots_json:
        conn.execute("UPDATE feedbacks SET screenshots = ?, updated_at = ? WHERE id = ?",
                     (dump_json(screenshots_json), utcnow(), feedback["id"]))
    data = feedback_row(conn, get_feedback(conn, project["id"], feedback["feedback_no"]),
                        with_evaluations=False)
    data["deduplicated"] = False
    return _ok(data)
