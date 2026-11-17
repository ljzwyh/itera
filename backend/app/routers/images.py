"""图片附件接口：上传、删除、原图与缩略图读取。

读取有两种方式：
- 签名链接：`?exp=<unix>&sig=<hmac>`，15 分钟有效，签名绑定图片所属项目；
- 登录态：`Authorization: Bearer <token>` + `X-Project-Key`，且仅限本项目成员。
签名链接不会放宽原有权限，只是让 Agent 无需额外请求头即可取图。
"""

from __future__ import annotations

import sqlite3

from fastapi import APIRouter, Depends, Header
from fastapi.responses import FileResponse

from ..auth import Principal, current_principal, require_not_observer, require_project, resolve_principal
from ..common import ApiError
from ..database import get_db
from ..services import images as image_service

router = APIRouter()


def _ok(data):
    return {"ok": True, "data": data}


@router.post("/api/projects/{project_key}/images")
def upload_image(project_key: str, payload: dict, principal: Principal = Depends(current_principal),
                 conn: sqlite3.Connection = Depends(get_db)):
    require_project(principal, project_key)
    require_not_observer(principal)
    data = image_service.add_image(
        conn,
        principal.project_id,
        str(payload.get("owner_type") or ""),
        str(payload.get("owner_no") or ""),
        str(payload.get("filename") or ""),
        str(payload.get("content_base64") or ""),
        principal.member_id,
    )
    return _ok(data)


@router.delete("/api/images/{image_id}")
def delete_image(image_id: str, principal: Principal = Depends(current_principal),
                 conn: sqlite3.Connection = Depends(get_db)):
    return _ok(image_service.delete_image(conn, principal, image_id))


def _read(image_id: str, thumb: bool, exp: str | None, sig: str | None,
          authorization: str | None, x_project_key: str | None,
          conn: sqlite3.Connection) -> FileResponse:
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
            raise ApiError("PROJECT_MISMATCH", "不能读取其他项目的图片", 403)
    project = conn.execute("SELECT status FROM projects WHERE id = ?", (row["project_id"],)).fetchone()
    if project and project["status"] == "ARCHIVED":
        raise ApiError("PROJECT_ARCHIVED", "项目已归档，图片链接已失效", 410)
    path = image_service.image_path(conn, row, thumb=thumb)
    return FileResponse(
        path,
        media_type="image/jpeg" if thumb else row["mime"],
        headers={
            "Cache-Control": "private, max-age=300",
            "X-Content-Type-Options": "nosniff",
        },
    )


@router.get("/api/images/{image_id}")
def read_image(image_id: str, exp: str | None = None, sig: str | None = None,
               authorization: str | None = Header(default=None),
               x_project_key: str | None = Header(default=None),
               conn: sqlite3.Connection = Depends(get_db)):
    return _read(image_id, False, exp, sig, authorization, x_project_key, conn)


@router.get("/api/images/{image_id}/thumb")
def read_thumb(image_id: str, exp: str | None = None, sig: str | None = None,
               authorization: str | None = Header(default=None),
               x_project_key: str | None = Header(default=None),
               conn: sqlite3.Connection = Depends(get_db)):
    return _read(image_id, True, exp, sig, authorization, x_project_key, conn)
