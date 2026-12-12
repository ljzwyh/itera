"""附件接口：上传、删除、原图/文件下载与缩略图读取。

读取有两种方式：
- 签名链接：`?exp=<unix>&sig=<hmac>`，15 分钟有效，签名绑定附件所属项目；
- 登录态：`Authorization: Bearer <token>` + `X-Project-Key`，且仅限本项目成员。
签名链接不会放宽原有权限，只是让 Agent 无需额外请求头即可取图。
非图片附件一律以 Content-Disposition: attachment 下载，避免 html/svg 等被内联渲染。
"""

from __future__ import annotations

import sqlite3

from fastapi import APIRouter, Depends, Header
from fastapi.responses import FileResponse

from ..auth import Principal, current_principal, require_project, resolve_principal, require_write_access
from ..common import ApiError
from ..database import get_db
from ..services import images as image_service

router = APIRouter()


def _ok(data):
    return {"ok": True, "data": data}


@router.post("/api/projects/{project_key}/images")
def upload_image(project_key: str, payload: dict, principal: Principal = Depends(current_principal),
                 conn: sqlite3.Connection = Depends(get_db)):
    """网页端上传附件。

    owner_type=draft 是暂存通道：owner_no 固定为 `web:<成员ID>`，只允许本人稍后挂载；
    其余归属类型按原口径直接挂到反馈/条目/迭代/报告。
    """
    require_project(principal, project_key)
    require_write_access(principal)
    owner_type = str(payload.get("owner_type") or "")
    allow_draft = owner_type == image_service.STAGING_OWNER_TYPE
    owner_no = f"web:{principal.member_id}" if allow_draft else str(payload.get("owner_no") or "")
    data = image_service.add_image(
        conn,
        principal.project_id,
        owner_type,
        owner_no,
        str(payload.get("filename") or ""),
        str(payload.get("content_base64") or ""),
        principal.member_id,
        allow_draft=allow_draft,
    )
    return _ok(data)


@router.delete("/api/images/{image_id}")
def delete_image(image_id: str, principal: Principal = Depends(current_principal),
                 conn: sqlite3.Connection = Depends(get_db)):
    return _ok(image_service.delete_image(conn, principal, image_id))


def _read(image_id: str, thumb: bool, exp: str | None, sig: str | None,
          authorization: str | None, x_project_key: str | None,
          conn: sqlite3.Connection, download: bool = False) -> FileResponse:
    if exp or sig:
        row = image_service.verify_signed(conn, image_id, exp, sig)
    else:
        if not authorization:
            raise ApiError("UNAUTHENTICATED", "缺少登录态或签名链接参数", 401)
        if not authorization.lower().startswith("bearer "):
            raise ApiError("UNAUTHENTICATED", "凭据格式不合法", 401)
        principal = resolve_principal(conn, authorization[7:].strip(), x_project_key)
        row = image_service.get_image(conn, image_id)
        if int(row["project_id"]) != principal.project_id:
            raise ApiError("PROJECT_MISMATCH", "不能读取其他项目的附件", 403)
    project = conn.execute("SELECT status FROM projects WHERE id = ?", (row["project_id"],)).fetchone()
    if project and project["status"] == "ARCHIVED":
        raise ApiError("PROJECT_ARCHIVED", "项目已归档，附件链接已失效", 410)
    path = image_service.image_path(conn, row, thumb=thumb)
    name = row["original_name"] or row["file_name"]
    as_download = download or thumb is False and row["kind"] != "image"
    headers = {
        "Cache-Control": "private, max-age=300",
        "X-Content-Type-Options": "nosniff",
    }
    if not as_download:
        headers["Content-Disposition"] = "inline"
    return FileResponse(
        path,
        media_type="image/jpeg" if thumb else row["mime"],
        filename=name if as_download else None,
        headers=headers,
    )


@router.get("/api/images/{image_id}")
def read_image(image_id: str, exp: str | None = None, sig: str | None = None,
               download: bool = False,
               authorization: str | None = Header(default=None),
               x_project_key: str | None = Header(default=None),
               conn: sqlite3.Connection = Depends(get_db)):
    return _read(image_id, False, exp, sig, authorization, x_project_key, conn, download=download)


@router.get("/api/images/{image_id}/thumb")
def read_thumb(image_id: str, exp: str | None = None, sig: str | None = None,
               authorization: str | None = Header(default=None),
               x_project_key: str | None = Header(default=None),
               conn: sqlite3.Connection = Depends(get_db)):
    return _read(image_id, True, exp, sig, authorization, x_project_key, conn)
