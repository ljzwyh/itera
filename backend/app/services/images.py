"""附件：图片与通用文件的类型校验、缩略图、签名链接、归属与暂存管理。

存储布局：`<UPLOAD_DIR>/<project_key>/images/<随机 id>.<ext>`，图片缩略图为 `<id>_thumb.jpg`。
文件名不使用用户输入，随机 id 不可猜测；下载名经过清洗后仅用于 Content-Disposition。
图片与文件共用 `images` 表：owner、签名、暂存 TTL、数量限制与审计口径完全一致，
kind 字段区分 image / file，非图片附件没有缩略图与宽高。
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import io
import logging
import re
import secrets
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

from PIL import Image as PILImage
from PIL import ImageOps, UnidentifiedImageError

from ..auth import is_read_only
from ..common import ApiError, utcnow
from ..config import (
    IMAGE_DRAFT_CLEANUP_ENABLED,
    IMAGE_DRAFT_TTL_HOURS,
    IMAGE_SIGN_TTL_SECONDS,
    IMAGE_SIGNING_KEY_PATH,
    IMAGE_THUMB_MAX_BYTES,
    IMAGE_THUMB_MAX_EDGE,
    MAX_FILE_BYTES,
    MAX_IMAGE_BYTES,
    MAX_IMAGES_PER_OWNER,
    PUBLIC_URL,
    PUBLIC_URL_ISSUE,
    UPLOAD_DIR,
)
from ..store import audit

logger = logging.getLogger("itera")

MIME_EXT = {
    "image/jpeg": ".jpg",
    "image/png": ".png",
    "image/gif": ".gif",
    "image/webp": ".webp",
}
ALLOWED_MIME_LABEL = "jpg / jpeg / png / webp / gif"
# 非图片文件：扩展名 →（下载 MIME、文件头校验类型）。扩展名与 MIME、文件头三重校验。
FILE_RULES = {
    "pdf": ("application/pdf", "pdf"),
    "doc": ("application/msword", "ole"),
    "docx": ("application/vnd.openxmlformats-officedocument.wordprocessingml.document", "zip"),
    "xls": ("application/vnd.ms-excel", "ole"),
    "xlsx": ("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "zip"),
    "ppt": ("application/vnd.ms-powerpoint", "ole"),
    "pptx": ("application/vnd.openxmlformats-officedocument.presentationml.presentation", "zip"),
    "txt": ("text/plain", "text"),
    "log": ("text/plain", "text"),
    "md": ("text/markdown", "text"),
    "csv": ("text/csv", "text"),
    "json": ("application/json", "text"),
    "zip": ("application/zip", "zip"),
    "mp4": ("video/mp4", "mp4"),
    "webm": ("video/webm", "webm"),
}
ALLOWED_FILE_LABEL = "pdf / doc / docx / xls / xlsx / ppt / pptx / txt / log / md / csv / json / zip / mp4 / webm"
OWNER_TYPES = ("feedback", "work_item", "iteration", "report")
# 附件暂存归属：先落 draft，提交反馈/条目时再挂到目标对象。
STAGING_OWNER_TYPE = "draft"
ATTACHMENT_PLACEHOLDER = re.compile(r"itera://(?:image|file)/([A-Za-z0-9_-]{6,64})")


def detect_mime(blob: bytes) -> str | None:
    """只按文件头识别真实图片类型，扩展名不参与判断。"""
    if blob.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if blob.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if blob.startswith(b"GIF87a") or blob.startswith(b"GIF89a"):
        return "image/gif"
    if len(blob) >= 12 and blob[:4] == b"RIFF" and blob[8:12] == b"WEBP":
        return "image/webp"
    return None


def safe_filename(raw: str, fallback: str = "attachment") -> str:
    """清洗下载文件名：去目录、控制字符与非法符号，避免路径穿越与响应头注入。"""
    name = re.split(r"[\\/]", str(raw or ""))[-1]
    name = name.replace("\x00", "").strip()
    name = re.sub(r"[^\w.\- ()\u4e00-\u9fff]", "_", name)
    if not name or name in {".", ".."}:
        return fallback
    return name[:120]


def _check_file_magic(magic: str, blob: bytes) -> bool:
    if magic == "pdf":
        return blob.startswith(b"%PDF-")
    if magic == "zip":
        return blob.startswith(b"PK\x03\x04")
    if magic == "ole":
        return blob.startswith(b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1")
    if magic == "mp4":
        return len(blob) >= 12 and blob[4:8] == b"ftyp"
    if magic == "webm":
        return blob.startswith(b"\x1aE\xdf\xa3")
    if magic == "text":
        try:
            text = blob.decode("utf-8")
        except UnicodeDecodeError:
            return False
        return "\x00" not in text
    return False


def detect_attachment(blob: bytes, filename: str) -> tuple[str, str, str]:
    """返回（kind、MIME、扩展名）；图片按文件头识别，文件按扩展名 + 文件头双重校验。"""
    mime = detect_mime(blob)
    if mime:
        return "image", mime, MIME_EXT[mime]
    ext = Path(str(filename or "")).suffix.lower().lstrip(".")
    if ext not in FILE_RULES:
        raise ApiError(
            "INVALID_FILE_TYPE",
            f"不支持的文件类型，仅允许 {ALLOWED_FILE_LABEL} 与 {ALLOWED_MIME_LABEL}",
            400,
            {"allowed_files": list(FILE_RULES), "allowed_images": list(MIME_EXT)},
        )
    mime, magic = FILE_RULES[ext]
    if not _check_file_magic(magic, blob):
        raise ApiError("INVALID_FILE_TYPE", "文件内容与扩展名不匹配，已拒绝上传", 400,
                       {"filename": safe_filename(filename), "expected": ext})
    return "file", mime, f".{ext}"


def _require_owner(conn: sqlite3.Connection, project_id: int, owner_type: str, owner_no: str,
                   allow_draft: bool = False) -> None:
    if owner_type == STAGING_OWNER_TYPE:
        if not allow_draft:
            raise ApiError("INVALID_OWNER_TYPE", "暂存归属仅允许通过暂存上传入口使用", 400,
                           {"allowed": list(OWNER_TYPES)})
        if not owner_no:
            raise ApiError("MISSING_OWNER", "缺少附件暂存归属编号", 400)
        return
    if owner_type not in OWNER_TYPES:
        raise ApiError("INVALID_OWNER_TYPE", "附件挂载对象类型不合法", 400,
                       {"allowed": list(OWNER_TYPES)})
    if not owner_no:
        raise ApiError("MISSING_OWNER", "缺少附件挂载对象编号", 400)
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
        raise ApiError("OWNER_NOT_FOUND", "附件挂载对象不存在", 404,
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
        raise ApiError("INVALID_IMAGE", "附件内容为空或不是合法 base64", 400) from exc


def add_image(
    conn: sqlite3.Connection,
    project_id: int,
    owner_type: str,
    owner_no: str,
    filename: str,
    content_base64: str,
    actor_member_id: int | None = None,
    allow_draft: bool = False,
) -> dict:
    """上传图片或文件（函数名保留兼容，实际按内容自动区分 kind）。"""
    _require_owner(conn, project_id, owner_type, owner_no, allow_draft=allow_draft)
    blob = _decode_base64(content_base64)
    if not blob:
        raise ApiError("INVALID_IMAGE", "附件内容为空", 400)
    kind, mime, ext = detect_attachment(blob, filename)
    limit = MAX_IMAGE_BYTES if kind == "image" else MAX_FILE_BYTES
    if len(blob) > limit:
        raise ApiError(
            "IMAGE_TOO_LARGE" if kind == "image" else "FILE_TOO_LARGE",
            f"{'单张图片' if kind == 'image' else '单个文件'}不得超过 {limit // (1024 * 1024)}MB",
            400,
            {"max_bytes": limit, "kind": kind},
        )
    count = conn.execute(
        "SELECT COUNT(*) AS n FROM images WHERE project_id = ? AND owner_type = ? AND owner_no = ? "
        "AND deleted_at IS NULL",
        (project_id, owner_type, owner_no),
    ).fetchone()["n"]
    # 暂存归属是上传通道，不是最终对象；单条 6 个附件的限制在挂载时统一校验。
    if owner_type != STAGING_OWNER_TYPE and count >= MAX_IMAGES_PER_OWNER:
        raise ApiError("TOO_MANY_IMAGES", f"单条最多 {MAX_IMAGES_PER_OWNER} 个附件", 400,
                       {"max_images": MAX_IMAGES_PER_OWNER, "max_attachments": MAX_IMAGES_PER_OWNER})

    thumb_blob, width, height = (b"", 0, 0)
    if kind == "image":
        thumb_blob, width, height = _build_thumbnail(blob)
    image_id = secrets.token_hex(16)
    folder = _image_dir(conn, project_id)
    file_name = f"{image_id}{ext}"
    thumb_name = f"{image_id}_thumb.jpg" if kind == "image" else ""
    (folder / file_name).write_bytes(blob)
    if thumb_name:
        (folder / thumb_name).write_bytes(thumb_blob)
    original_name = safe_filename(filename, f"attachment{ext}")
    try:
        conn.execute(
            "INSERT INTO images(id, project_id, owner_type, owner_no, kind, original_name, file_name, "
            "thumb_name, mime, width, height, size, created_by, created_at) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (image_id, project_id, owner_type, owner_no, kind, original_name, file_name,
             thumb_name, mime, width, height, len(blob), actor_member_id, utcnow()),
        )
    except Exception:
        (folder / file_name).unlink(missing_ok=True)
        if thumb_name:
            (folder / thumb_name).unlink(missing_ok=True)
        raise
    audit(conn, project_id, actor_member_id, "image_upload", owner_type, owner_no, None,
          {"image_id": image_id, "kind": kind, "mime": mime, "size": len(blob),
           "original_name": original_name})
    row = conn.execute("SELECT * FROM images WHERE id = ?", (image_id,)).fetchone()
    return image_payload(conn, row)


def attach_images(
    conn: sqlite3.Connection,
    project_id: int,
    owner_type: str,
    owner_no: str,
    image_ids: list,
    actor_member_id: int | None,
) -> list[dict]:
    """把暂存附件挂到反馈/条目等目标对象（显式 id 列表，校验严格）。

    只允许两类来源：已经属于该目标的附件（幂等重放），或本人通过暂存通道上传的 draft。
    挂载后统一按目标对象计数，仍受单条最多 6 个附件限制。
    """
    if owner_type not in OWNER_TYPES:
        raise ApiError("INVALID_OWNER_TYPE", "附件挂载对象类型不合法", 400,
                       {"allowed": list(OWNER_TYPES)})
    ordered: list[str] = []
    for raw in image_ids or []:
        image_id = str(raw or "").strip()
        if image_id and image_id not in ordered:
            ordered.append(image_id)
    if not ordered:
        return []
    current = conn.execute(
        "SELECT COUNT(*) AS n FROM images WHERE project_id = ? AND owner_type = ? AND owner_no = ? "
        "AND deleted_at IS NULL",
        (project_id, owner_type, owner_no),
    ).fetchone()["n"]
    rows: list[sqlite3.Row] = []
    to_move = 0
    for image_id in ordered:
        row = get_image(conn, image_id)
        if int(row["project_id"]) != project_id:
            raise ApiError("PROJECT_MISMATCH", "不能挂载其他项目的附件", 403, {"image_id": image_id})
        same_owner = row["owner_type"] == owner_type and row["owner_no"] == owner_no
        staged_by_actor = (
            row["owner_type"] == STAGING_OWNER_TYPE
            and actor_member_id is not None
            and int(row["created_by"] or 0) == int(actor_member_id)
        )
        if not same_owner and not staged_by_actor:
            raise ApiError("IMAGE_NOT_ATTACHABLE", "附件已挂载到其他对象，且不是当前成员上传的暂存附件", 409,
                           {"image_id": image_id, "owner_type": row["owner_type"], "owner_no": row["owner_no"]})
        if not same_owner:
            to_move += 1
        rows.append(row)
    if current + to_move > MAX_IMAGES_PER_OWNER:
        raise ApiError("TOO_MANY_IMAGES", f"单条最多 {MAX_IMAGES_PER_OWNER} 个附件", 400,
                       {"max_images": MAX_IMAGES_PER_OWNER, "max_attachments": MAX_IMAGES_PER_OWNER})
    for row in rows:
        if row["owner_type"] == owner_type and row["owner_no"] == owner_no:
            continue
        conn.execute(
            "UPDATE images SET owner_type = ?, owner_no = ? WHERE id = ?",
            (owner_type, owner_no, row["id"]),
        )
        audit(conn, project_id, actor_member_id, "image_attach", owner_type, owner_no,
              {"owner_type": row["owner_type"], "owner_no": row["owner_no"]},
              {"owner_type": owner_type, "owner_no": owner_no, "image_id": row["id"]})
    return [image_payload(conn, get_image(conn, row["id"])) for row in rows]


def extract_attachment_ids(texts) -> list[str]:
    """从正文中提取 itera://image/<id> 与 itera://file/<id> 引用，保持出现顺序。"""
    found: list[str] = []
    for text in texts or []:
        for match in ATTACHMENT_PLACEHOLDER.finditer(str(text or "")):
            if match.group(1) not in found:
                found.append(match.group(1))
    return found


def attach_content_attachments(
    conn: sqlite3.Connection,
    project_id: int,
    owner_type: str,
    owner_no: str,
    texts,
    actor_member_id: int | None = None,
    staged_owner_no: str | None = None,
    explicit_ids=None,
) -> list[dict]:
    """提交/更新正文时挂载附件：显式列表严格校验，正文引用宽松校验。

    正文引用只接受：已属于该对象的附件，或与 staged_owner_no 匹配的暂存附件
    （公开反馈匿名上传用），或当前成员本人上传的暂存附件。其他附件静默忽略，
    避免一段复制来的正文导致整条记录无法保存；超量仍然明确拒绝。
    """
    explicit = [str(item or "").strip() for item in (explicit_ids or []) if str(item or "").strip()]
    anonymous_staging = staged_owner_no is not None and actor_member_id is None
    if explicit and not anonymous_staging:
        attach_images(conn, project_id, owner_type, owner_no, explicit, actor_member_id)
    body_ids = extract_attachment_ids(texts)
    candidates = explicit + [image_id for image_id in body_ids if image_id not in explicit]
    if not candidates:
        return images_for(conn, project_id, owner_type, owner_no)
    # 匿名公开上传没有 actor，显式 id 也必须绑定本次上传令牌，不能借用他人的暂存附件。
    if explicit and anonymous_staging:
        for image_id in explicit:
            row = get_image(conn, image_id)
            if int(row["project_id"]) != project_id:
                raise ApiError("PROJECT_MISMATCH", "不能挂载其他项目的附件", 403, {"image_id": image_id})
            same_owner = row["owner_type"] == owner_type and row["owner_no"] == owner_no
            staged_by_token = row["owner_type"] == STAGING_OWNER_TYPE and row["owner_no"] == staged_owner_no
            if not same_owner and not staged_by_token:
                raise ApiError("IMAGE_NOT_ATTACHABLE", "附件不属于本次公开上传会话", 409,
                               {"image_id": image_id})
    current = conn.execute(
        "SELECT COUNT(*) AS n FROM images WHERE project_id = ? AND owner_type = ? AND owner_no = ? "
        "AND deleted_at IS NULL",
        (project_id, owner_type, owner_no),
    ).fetchone()["n"]
    to_move = 0
    movable: list[sqlite3.Row] = []
    for image_id in candidates:
        try:
            row = get_image(conn, image_id)
        except ApiError:
            if anonymous_staging and image_id in explicit:
                raise
            continue
        if int(row["project_id"]) != project_id:
            continue
        if row["owner_type"] == owner_type and row["owner_no"] == owner_no:
            continue
        staged = (
            row["owner_type"] == STAGING_OWNER_TYPE
            and (
                (staged_owner_no and row["owner_no"] == staged_owner_no)
                or (actor_member_id is not None and int(row["created_by"] or 0) == int(actor_member_id))
            )
        )
        if not staged:
            continue
        to_move += 1
        movable.append(row)
    if current + to_move > MAX_IMAGES_PER_OWNER:
        raise ApiError("TOO_MANY_IMAGES", f"单条最多 {MAX_IMAGES_PER_OWNER} 个附件", 400,
                       {"max_images": MAX_IMAGES_PER_OWNER, "max_attachments": MAX_IMAGES_PER_OWNER})
    for row in movable:
        conn.execute("UPDATE images SET owner_type = ?, owner_no = ? WHERE id = ?",
                     (owner_type, owner_no, row["id"]))
        audit(conn, project_id, actor_member_id, "image_attach", owner_type, owner_no,
              {"owner_type": row["owner_type"], "owner_no": row["owner_no"]},
              {"owner_type": owner_type, "owner_no": owner_no, "image_id": row["id"]})
    return images_for(conn, project_id, owner_type, owner_no)


def cleanup_expired_draft_images(conn: sqlite3.Connection) -> dict:
    """清理超过 TTL 仍未挂载的暂存附件（图片与文件同一口径）。

    只处理 owner_type=draft；已挂到 feedback/work_item/iteration/report 的附件不在此列。
    单行或单文件失败只记日志，不抛出：启动与上传都不能被清理任务拖垮。
    """
    summary = {
        "enabled": IMAGE_DRAFT_CLEANUP_ENABLED and IMAGE_DRAFT_TTL_HOURS > 0,
        "ttl_hours": IMAGE_DRAFT_TTL_HOURS,
        "removed": 0,
        "failed": 0,
    }
    if not summary["enabled"]:
        return summary
    cutoff = (datetime.now(timezone.utc) - timedelta(hours=IMAGE_DRAFT_TTL_HOURS)).isoformat(
        timespec="seconds"
    ).replace("+00:00", "Z")
    rows = conn.execute(
        "SELECT * FROM images WHERE owner_type = ? AND deleted_at IS NULL AND created_at < ?",
        (STAGING_OWNER_TYPE, cutoff),
    ).fetchall()
    for row in rows:
        try:
            conn.execute("UPDATE images SET deleted_at = ? WHERE id = ?", (utcnow(), row["id"]))
        except sqlite3.Error:
            summary["failed"] += 1
            logger.exception("暂存附件标记删除失败：image_id=%s", row["id"])
            continue
        folder = UPLOAD_DIR / _project_key(conn, row["project_id"]) / "images"
        for name in (row["file_name"], row["thumb_name"]):
            if not name:
                continue
            try:
                (folder / name).unlink(missing_ok=True)
            except OSError:
                summary["failed"] += 1
                logger.exception("暂存附件文件删除失败：image_id=%s file=%s", row["id"], name)
        summary["removed"] += 1
    if summary["removed"] or summary["failed"]:
        logger.info("暂存附件清理完成：删除 %s 个，失败 %s 项", summary["removed"], summary["failed"])
    return summary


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


def _signed(image_id: str, project_id: int, thumb: bool = False,
            download: bool = False) -> tuple[str, str]:
    exp = int(time.time()) + IMAGE_SIGN_TTL_SECONDS
    sig = _signature(image_id, exp, project_id)
    suffix = "/thumb" if thumb else ""
    query = f"exp={exp}&sig={sig}"
    if download:
        query += "&download=1"
    url = f"{PUBLIC_URL}/api/images/{image_id}{suffix}?{query}"
    expires_at = datetime.fromtimestamp(exp, timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    return url, expires_at


def signed_url(image_id: str, project_id: int) -> tuple[str, str]:
    return _signed(image_id, project_id, False)


def image_payload(conn: sqlite3.Connection, row: sqlite3.Row) -> dict:
    keys = row.keys()
    kind = row["kind"] if "kind" in keys else "image"
    original_name = row["original_name"] if "original_name" in keys else ""
    is_image = kind == "image"
    url, expires_at = _signed(row["id"], row["project_id"], download=not is_image)
    thumb_url, _ = _signed(row["id"], row["project_id"], True) if is_image else (None, None)
    download_url, _ = _signed(row["id"], row["project_id"], download=True)
    return {
        "id": row["id"],
        "kind": kind,
        "is_image": is_image,
        "original_name": original_name,
        "owner_type": row["owner_type"],
        "owner_no": row["owner_no"],
        "mime": row["mime"],
        "width": row["width"],
        "height": row["height"],
        "size": row["size"],
        "thumb_url": f"/api/images/{row['id']}/thumb" if is_image else None,
        "original_url": f"/api/images/{row['id']}",
        "download_url": f"/api/images/{row['id']}?download=1",
        "signed_url": url,
        "signed_thumb_url": thumb_url,
        "signed_download_url": download_url,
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
        raise ApiError("IMAGE_NOT_FOUND", "附件不存在或已删除", 404)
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
    if thumb and not row["thumb_name"]:
        raise ApiError("NOT_AN_IMAGE", "该附件不是图片，没有缩略图", 404)
    path = folder / (row["thumb_name"] if thumb else row["file_name"])
    if not path.exists():
        raise ApiError("IMAGE_FILE_MISSING", "附件文件缺失", 404)
    return path


def delete_image(conn: sqlite3.Connection, principal, image_id: str) -> dict:
    row = get_image(conn, image_id)
    if int(row["project_id"]) != principal.project_id:
        raise ApiError("PROJECT_MISMATCH", "不能删除其他项目的附件", 403)
    if is_read_only(principal):
        raise ApiError("FORBIDDEN", "项目成员无功能角色，不能删除附件", 403)
    conn.execute("UPDATE images SET deleted_at = ? WHERE id = ?", (utcnow(), image_id))
    folder = UPLOAD_DIR / _project_key(conn, row["project_id"]) / "images"
    for name in (row["file_name"], row["thumb_name"]):
        if not name:
            continue
        try:
            (folder / name).unlink(missing_ok=True)
        except OSError:
            logger.exception("附件文件删除失败：image_id=%s file=%s", image_id, name)
    audit(conn, principal.project_id, principal.member_id, "image_delete", row["owner_type"],
          row["owner_no"], {"image_id": image_id}, None)
    payload = image_payload(conn, row)
    payload["deleted"] = True
    return payload
