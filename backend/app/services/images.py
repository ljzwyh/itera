"""图片附件：魔数校验、宽高探测、缩略图、签名链接与归属校验。

存储布局：`<UPLOAD_DIR>/<project_key>/images/<随机 id>.<ext>`，缩略图为 `<id>_thumb.jpg`。
文件名不使用用户输入，随机 id 不可猜测；备份时随数据卷一起打包。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import io
import secrets
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path

from PIL import Image as PILImage
from PIL import ImageOps, UnidentifiedImageError

from ..auth import is_read_only
from ..common import ApiError, utcnow
from ..config import (
    IMAGE_SIGN_TTL_SECONDS,
    IMAGE_SIGNING_KEY_PATH,
    IMAGE_THUMB_MAX_BYTES,
    IMAGE_THUMB_MAX_EDGE,
    MAX_IMAGE_BYTES,
    MAX_IMAGES_PER_OWNER,
    PUBLIC_URL,
    PUBLIC_URL_ISSUE,
    UPLOAD_DIR,
)
from ..store import audit

MIME_EXT = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/gif": ".gif",
    "image/webp": ".webp",
}
ALLOWED_MIME_LABEL = "jpg / jpeg / png / webp / gif"
OWNER_TYPES = ("feedback", "work_item", "iteration", "report")


def detect_mime(blob: bytes) -> str | None:
    """只按文件头识别真实类型，扩展名不参与判断。"""
    if blob.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if blob.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if blob.startswith(b"GIF87a") or blob.startswith(b"GIF89a"):
        return "image/gif"
    if len(blob) >= 12 and blob[:4] == b"RIFF" and blob[8:12] == b"WEBP":
        return "image/webp"
    return None


def _require_owner(conn: sqlite3.Connection, project_id: int, owner_type: str, owner_no: str) -> None:
    if owner_type not in OWNER_TYPES:
        raise ApiError("INVALID_OWNER_TYPE", "图片挂载对象类型不合法", 400,
                       {"allowed": list(OWNER_TYPES)})
    if not owner_no:
        raise ApiError("MISSING_OWNER", "缺少图片挂载对象编号", 400)
    if owner_type == "feedback":
        row = conn.execute(
            "SELECT 1 FROM feedbacks WHERE project_id = ? AND feedback_no = ?", (project_id, owner_no)
        ).fetchone()
    elif owner_type == "work_item":
        row = conn.execute(
            "SELECT 1 FROM work_items WHERE project_id = ? AND item_no = ?", (project_id, owner_no)
        ).fetchone()
    else:  # iteration / report 都落在同一个迭代上
        row = conn.execute(
            "SELECT 1 FROM iterations WHERE project_id = ? AND iteration_no = ?", (project_id, owner_no)
        ).fetchone()
    if not row:
        raise ApiError("OWNER_NOT_FOUND", "图片挂载对象不存在", 404,
                       {"owner_type": owner_type, "owner_no": owner_no})


def _project_key(conn: sqlite3.Connection, project_id: int) -> str:
    row = conn.execute("SELECT project_key FROM projects WHERE id = ?", (project_id,)).fetchone()
    return row["project_key"] if row else "unknown"


def _image_dir(conn: sqlite3.Connection, project_id: int) -> Path:
    folder = UPLOAD_DIR / _project_key(conn, project_id) / "images"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _build_thumbnail(blob: bytes) -> tuple[bytes, int, int]:
    """返回（缩略图字节、原图宽、原图高）。缩略图最长边不超过配置值，体积尽量 ≤300KB。"""
    try:
        with PILImage.open(io.BytesIO(blob)) as probe:
            probe.load()
            probe = ImageOps.exif_transpose(probe)
            width, height = probe.size
            if getattr(probe, "is_animated", False):
                probe.seek(0)
            if probe.mode in ("RGBA", "LA", "P"):
                rgba = probe.convert("RGBA")
                canvas = PILImage.new("RGB", rgba.size, (255, 255, 255))
                canvas.paste(rgba, mask=rgba.split()[-1])
                image = canvas
            else:
                image = probe.convert("RGB")
            image.thumbnail((IMAGE_THUMB_MAX_EDGE, IMAGE_THUMB_MAX_EDGE), PILImage.Resampling.LANCZOS)
            data = _encode_jpeg(image)
            while len(data) > IMAGE_THUMB_MAX_BYTES and min(image.size) > 320:
                image = image.resize(
                    (max(1, int(image.width * 0.85)), max(1, int(image.height * 0.85))),
                    PILImage.Resampling.LANCZOS,
                )
                data = _encode_jpeg(image)
            return data, width, height
    except (UnidentifiedImageError, OSError, ValueError, PILImage.DecompressionBombError) as exc:
        raise ApiError("INVALID_IMAGE", "文件不是可解析的图片", 400) from exc


def _encode_jpeg(image: PILImage.Image) -> bytes:
    quality = 85
    while True:
        buffer = io.BytesIO()
        image.save(buffer, format="JPEG", quality=quality, optimize=True)
        data = buffer.getvalue()
        if len(data) <= IMAGE_THUMB_MAX_BYTES or quality <= 45:
            return data
        quality -= 10


def _decode_base64(raw: str) -> bytes:
    text = str(raw or "")
    if "," in text and text.strip().startswith("data:"):
        text = text.split(",", 1)[1]
    try:
        return base64.b64decode(text, validate=True)
    except Exception as exc:
        raise ApiError("INVALID_IMAGE", "图片内容为空或不是合法 base64", 400) from exc


def add_image(
    conn: sqlite3.Connection,
    project_id: int,
    owner_type: str,
    owner_no: str,
    filename: str,
    content_base64: str,
    actor_member_id: int | None = None,
) -> dict:
    _require_owner(conn, project_id, owner_type, owner_no)
    blob = _decode_base64(content_base64)
    if not blob:
        raise ApiError("INVALID_IMAGE", "图片内容为空", 400)
    if len(blob) > MAX_IMAGE_BYTES:
        raise ApiError("IMAGE_TOO_LARGE", f"单张图片不得超过 {MAX_IMAGE_BYTES // (1024 * 1024)}MB", 400,
                       {"max_bytes": MAX_IMAGE_BYTES})
    mime = detect_mime(blob)
    if not mime:
        raise ApiError("INVALID_IMAGE_TYPE", f"仅支持 {ALLOWED_MIME_LABEL}", 400)
    count = conn.execute(
        "SELECT COUNT(*) AS n FROM images WHERE project_id = ? AND owner_type = ? AND owner_no = ? "
        "AND deleted_at IS NULL",
        (project_id, owner_type, owner_no),
    ).fetchone()["n"]
    if count >= MAX_IMAGES_PER_OWNER:
        raise ApiError("TOO_MANY_IMAGES", f"单条最多 {MAX_IMAGES_PER_OWNER} 张图片", 400,
                       {"max_images": MAX_IMAGES_PER_OWNER})

    thumb_blob, width, height = _build_thumbnail(blob)
    image_id = secrets.token_hex(16)
    ext = MIME_EXT[mime]
    folder = _image_dir(conn, project_id)
    file_name = f"{image_id}{ext}"
    thumb_name = f"{image_id}_thumb.jpg"
    (folder / file_name).write_bytes(blob)
    (folder / thumb_name).write_bytes(thumb_blob)
    try:
        conn.execute(
            "INSERT INTO images(id, project_id, owner_type, owner_no, file_name, thumb_name, mime, width, height, "
            "size, created_by, created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            (image_id, project_id, owner_type, owner_no, file_name, thumb_name, mime, width, height,
             len(blob), actor_member_id, utcnow()),
        )
    except Exception:
        (folder / file_name).unlink(missing_ok=True)
        (folder / thumb_name).unlink(missing_ok=True)
        raise
    safe_name = Path(str(filename or file_name)).name[:120]
    audit(conn, project_id, actor_member_id, "image_upload", owner_type, owner_no, None,
          {"image_id": image_id, "mime": mime, "size": len(blob), "original_name": safe_name})
    row = conn.execute("SELECT * FROM images WHERE id = ?", (image_id,)).fetchone()
    return image_payload(conn, row)


def _signing_key() -> bytes:
    path = IMAGE_SIGNING_KEY_PATH
    if path.exists():
        key = path.read_bytes().strip()
        if key:
            return key
    path.parent.mkdir(parents=True, exist_ok=True)
    key = secrets.token_hex(32).encode()
    path.write_bytes(key)
    try:
        path.chmod(0o600)
    except OSError:
        pass
    return key


def _signature(image_id: str, exp: int, project_id: int) -> str:
    message = f"{image_id}|{exp}|{project_id}".encode()
    return hmac.new(_signing_key(), message, hashlib.sha256).hexdigest()


def _signed(image_id: str, project_id: int, thumb: bool = False) -> tuple[str, str]:
    exp = int(time.time()) + IMAGE_SIGN_TTL_SECONDS
    sig = _signature(image_id, exp, project_id)
    suffix = "/thumb" if thumb else ""
    url = f"{PUBLIC_URL}/api/images/{image_id}{suffix}?exp={exp}&sig={sig}"
    expires_at = datetime.fromtimestamp(exp, timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    return url, expires_at


def signed_url(image_id: str, project_id: int) -> tuple[str, str]:
    return _signed(image_id, project_id, False)


def image_payload(conn: sqlite3.Connection, row: sqlite3.Row) -> dict:
    url, expires_at = _signed(row["id"], row["project_id"])
    thumb_url, _ = _signed(row["id"], row["project_id"], True)
    return {
        "id": row["id"],
        "owner_type": row["owner_type"],
        "owner_no": row["owner_no"],
        "mime": row["mime"],
        "width": row["width"],
        "height": row["height"],
        "size": row["size"],
        "thumb_url": f"/api/images/{row['id']}/thumb",
        "original_url": f"/api/images/{row['id']}",
        "signed_url": url,
        "signed_thumb_url": thumb_url,
        "signed_expires_at": expires_at,
        "signed_url_warning": PUBLIC_URL_ISSUE,
        "created_at": row["created_at"],
    }


def images_for(conn: sqlite3.Connection, project_id: int, owner_type: str, owner_no: str) -> list[dict]:
    rows = conn.execute(
        "SELECT * FROM images WHERE project_id = ? AND owner_type = ? AND owner_no = ? "
        "AND deleted_at IS NULL ORDER BY created_at ASC, id ASC",
        (project_id, owner_type, owner_no),
    ).fetchall()
    return [image_payload(conn, row) for row in rows]


def get_image(conn: sqlite3.Connection, image_id: str) -> sqlite3.Row:
    row = conn.execute(
        "SELECT * FROM images WHERE id = ? AND deleted_at IS NULL", (image_id,)
    ).fetchone()
    if not row:
        raise ApiError("IMAGE_NOT_FOUND", "图片不存在或已删除", 404)
    return row


def verify_signed(conn: sqlite3.Connection, image_id: str, exp: str | None, sig: str | None) -> sqlite3.Row:
    row = get_image(conn, image_id)
    try:
        expires = int(exp or "0")
    except ValueError as exc:
        raise ApiError("SIGNATURE_INVALID", "签名链接参数不合法", 401) from exc
    if expires < int(time.time()):
        raise ApiError("SIGNATURE_EXPIRED", "签名链接已过期，请重新获取", 401)
    expected = _signature(image_id, expires, row["project_id"])
    if not sig or not hmac.compare_digest(sig, expected):
        raise ApiError("SIGNATURE_INVALID", "签名校验失败", 401)
    return row


def image_path(conn: sqlite3.Connection, row: sqlite3.Row, thumb: bool = False) -> Path:
    folder = UPLOAD_DIR / _project_key(conn, row["project_id"]) / "images"
    path = folder / (row["thumb_name"] if thumb else row["file_name"])
    if not path.exists():
        raise ApiError("IMAGE_FILE_MISSING", "图片文件缺失", 404)
    return path


def delete_image(conn: sqlite3.Connection, principal, image_id: str) -> dict:
    row = get_image(conn, image_id)
    if int(row["project_id"]) != principal.project_id:
        raise ApiError("PROJECT_MISMATCH", "不能删除其他项目的图片", 403)
    if is_read_only(principal):
        raise ApiError("FORBIDDEN", "项目成员无功能角色，不能删除图片", 403)
    conn.execute("UPDATE images SET deleted_at = ? WHERE id = ?", (utcnow(), image_id))
    audit(conn, principal.project_id, principal.member_id, "image_delete", row["owner_type"],
          row["owner_no"], {"image_id": image_id}, None)
    payload = image_payload(conn, row)
    payload["deleted"] = True
    return payload
