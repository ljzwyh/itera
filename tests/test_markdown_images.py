"""池子正文 Markdown、长度校验与 C20 → image_ids 链路契约测试。

运行：python tests/test_markdown_images.py
使用临时数据库与临时上传目录，不触碰 storage/ 下的真实数据。

覆盖：
- 标题 200 / 正文 20000 字符上限：C11 创建、C12 修改、公开反馈入口。
- C20 上传暂存图片 → C10 / C11 / C4 用 image_ids 挂载；base64 旧参数兼容。
- 跨项目、他人暂存图片、超过 6 张的挂载拒绝。
- 前端渲染函数与表单限制的静态断言（app.js / public-feedback.html）。
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORK = Path(tempfile.mkdtemp(prefix="itera-md-img-"))
os.environ["ITERA_DATA_DIR"] = str(WORK)
os.environ["ITERA_DB_PATH"] = str(WORK / "itera.db")
os.environ["ITERA_UPLOAD_DIR"] = str(WORK / "uploads")
os.environ["ITERA_IMAGE_SIGNING_KEY_PATH"] = str(WORK / ".image-signing-key")
sys.path.insert(0, str(ROOT / "backend"))

from fastapi.testclient import TestClient  # noqa: E402

from app.database import connect  # noqa: E402
from app.config import UPLOAD_DIR  # noqa: E402
from app.services.images import cleanup_expired_draft_images  # noqa: E402
from app.main import app  # noqa: E402

PROJECT_KEY = "itera-md-img"
OTHER_PROJECT_KEY = "itera-md-other"
FULL_ROLES = ["project_admin", "requirement_admin", "reviewer", "executor"]

AGENT_ID = "agt_md_main"
AGENT_TOKEN = f"{AGENT_ID}.test-secret"
OTHER_AGENT_ID = "agt_md_other"
OTHER_AGENT_TOKEN = f"{OTHER_AGENT_ID}.test-secret"
WEB_TOKEN = "sess_test_web"
WEB_HEADERS = {"Authorization": f"Bearer {WEB_TOKEN}", "X-Project-Key": PROJECT_KEY}

ITERATION_NO = "IT-test-0001"
# 1x1 透明 PNG，Pillow 可解析，避免引入图片素材文件。
PNG_BASE64 = (
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


def _now() -> str:
    return "2026-12-11T00:00:00+00:00"


def reset_db() -> None:
    conn = connect()
    try:
        conn.execute("PRAGMA foreign_keys = OFF")
        for table in (
            "iteration_release_note_versions", "iteration_memory_reviews", "iteration_items",
            "iterations", "project_memories", "idempotency_keys", "audit_logs", "notifications",
            "images", "evaluations", "feedbacks", "work_items", "members", "projects",
            "strategy_versions", "project_overviews", "sessions", "accounts",
        ):
            conn.execute(f"DELETE FROM {table}")
        now = _now()
        project_id = conn.execute(
            "INSERT INTO projects(project_key, name, timezone, item_limit, min_fill, created_at) "
            "VALUES(?, ?, 'Asia/Shanghai', 16, 5, ?)",
            (PROJECT_KEY, PROJECT_KEY, now),
        ).lastrowid
        account_id = conn.execute(
            "INSERT INTO accounts(username, password_hash, display_name, active, created_at) "
            "VALUES('web_tester', 'x', '网页测试', 1, ?)",
            (now,),
        ).lastrowid
        conn.execute(
            "INSERT INTO sessions(token, account_id, created_at, expires_at) VALUES(?, ?, ?, ?)",
            (WEB_TOKEN, account_id, now, "2099-01-01T00:00:00+00:00"),
        )
        owner_id = conn.execute(
            "INSERT INTO members(project_id, kind, name, account_id, roles, active, joined_at, created_at) "
            "VALUES(?, 'human', '测试负责人', ?, ?, 1, ?, ?)",
            (project_id, account_id, json.dumps(FULL_ROLES), now, now),
        ).lastrowid
        agent_ids = {}
        for client_id in (AGENT_ID, OTHER_AGENT_ID):
            agent_ids[client_id] = conn.execute(
                "INSERT INTO members(project_id, kind, name, owner_member_id, client_id, secret_hash, roles, "
                "active, joined_at, created_at) VALUES(?, 'agent', ?, ?, ?, ?, ?, 1, ?, ?)",
                (project_id, client_id, owner_id, client_id,
                 hashlib.sha256("test-secret".encode()).hexdigest(),
                 json.dumps(["agent_member", *FULL_ROLES]), now, now),
            ).lastrowid
        conn.execute(
            "INSERT INTO iterations(project_id, iteration_no, seq, status, creation_path, strategy_version, "
            "executor_member_id, started_at, stage, created_at, updated_at) "
            "VALUES(?, ?, 1, 'IN_EXECUTION', 'AGENT_DRAFT', 1, ?, ?, 'IN_DEV', ?, ?)",
            (project_id, ITERATION_NO, agent_ids[AGENT_ID], now, now, now),
        )
        other_project_id = conn.execute(
            "INSERT INTO projects(project_key, name, timezone, item_limit, min_fill, created_at) "
            "VALUES(?, ?, 'Asia/Shanghai', 16, 5, ?)",
            (OTHER_PROJECT_KEY, OTHER_PROJECT_KEY, now),
        ).lastrowid
        conn.execute(
            "INSERT INTO images(id, project_id, owner_type, owner_no, file_name, thumb_name, mime, width, "
            "height, size, created_by, created_at) "
            "VALUES('img_other_project', ?, 'draft', ?, 'other.png', 'other_thumb.png', 'image/png', 1, 1, 68, ?, ?)",
            (other_project_id, OTHER_AGENT_ID, agent_ids[OTHER_AGENT_ID], now),
        )
        conn.commit()
        conn.execute("PRAGMA foreign_keys = ON")
    finally:
        conn.close()


class MarkdownAndImageTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)

    def setUp(self):
        reset_db()

    def _post(self, path, payload, token=AGENT_TOKEN):
        return self.client.post(path, json=payload, headers={"Authorization": f"Bearer {token}"})

    def _upload(self, token=AGENT_TOKEN, key="upload"):
        response = self._post("/commands/c20", {
            "filename": "shot.png",
            "content_base64": PNG_BASE64,
            "idempotency_key": key,
        }, token=token)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["data"]["image_id"]

    def test_health_and_tool_count_version(self):
        health = self.client.get("/api/health")
        self.assertEqual(health.status_code, 200, health.text)
        self.assertEqual(health.json()["data"]["version"], "1.16.2")
        guide = self.client.get("/commands/c7", headers={"Authorization": f"Bearer {AGENT_TOKEN}"})
        self.assertEqual(guide.status_code, 200, guide.text)
        environment = guide.json()["data"]["environment"]
        self.assertEqual(environment["server_version"], "1.16.2")
        self.assertEqual(environment["available_tools"], 20)

    # ---- 长度校验 ----

    def test_c11_title_over_limit(self):
        response = self._post("/commands/c11/workitems", {
            "type": "REQ", "title": "标" * 201, "description": "描述",
            "domain": "测试域", "acceptance": "验收",
            "user_role": "测试", "scenario": "测试", "expectation": "测试",
            "idempotency_key": "len-title",
        })
        self.assertEqual(response.status_code, 400, response.text)
        self.assertEqual(response.json()["error"]["code"], "TITLE_TOO_LONG")

    def test_c11_description_over_limit(self):
        response = self._post("/commands/c11/workitems", {
            "type": "REQ", "title": "长度校验", "description": "正" * 20001,
            "domain": "测试域", "acceptance": "验收",
            "user_role": "测试", "scenario": "测试", "expectation": "测试",
            "idempotency_key": "len-desc",
        })
        self.assertEqual(response.status_code, 400, response.text)
        self.assertEqual(response.json()["error"]["code"], "CONTENT_TOO_LONG")
        self.assertEqual(response.json()["error"]["details"]["field"], "description")

    def test_c11_acceptance_over_limit(self):
        response = self._post("/commands/c11/workitems", {
            "type": "REQ", "title": "长度校验", "description": "描述", "acceptance": "验" * 20001,
            "domain": "测试域",
            "user_role": "测试", "scenario": "测试", "expectation": "测试",
            "idempotency_key": "len-acceptance",
        })
        self.assertEqual(response.status_code, 400, response.text)
        self.assertEqual(response.json()["error"]["code"], "CONTENT_TOO_LONG")
        self.assertEqual(response.json()["error"]["details"]["field"], "acceptance")

    def test_c12_boundary_and_over_limit(self):
        created = self._post("/commands/c11/workitems", {
            "type": "REQ", "title": "长度校验", "description": "描述",
            "domain": "测试域", "acceptance": "验收",
            "user_role": "测试", "scenario": "测试", "expectation": "测试",
            "idempotency_key": "len-create",
        })
        self.assertEqual(created.status_code, 200, created.text)
        item_no = created.json()["data"]["item_no"]
        ok = self._post("/commands/c12", {
            "kind": "REQ", "target_no": item_no,
            "changes": {"description": "正" * 20000}, "idempotency_key": "len-boundary",
        })
        self.assertEqual(ok.status_code, 200, ok.text)
        bad = self._post("/commands/c12", {
            "kind": "REQ", "target_no": item_no,
            "changes": {"title": "标" * 201}, "idempotency_key": "len-update-bad",
        })
        self.assertEqual(bad.status_code, 400, bad.text)
        self.assertEqual(bad.json()["error"]["code"], "TITLE_TOO_LONG")

    def test_public_feedback_limits(self):
        bad_title = self.client.post(f"/api/public/f/{PROJECT_KEY}", json={
            "title": "标" * 201, "description": "描述",
        })
        self.assertEqual(bad_title.status_code, 400, bad_title.text)
        self.assertEqual(bad_title.json()["error"]["code"], "TITLE_TOO_LONG")
        bad_desc = self.client.post(f"/api/public/f/{PROJECT_KEY}", json={
            "title": "公开反馈", "description": "正" * 20001,
        })
        self.assertEqual(bad_desc.status_code, 400, bad_desc.text)
        self.assertEqual(bad_desc.json()["error"]["code"], "CONTENT_TOO_LONG")

    # ---- C20 → image_ids ----

    def test_c20_then_c10_attaches_image(self):
        image_id = self._upload(key="c10-upload")
        response = self._post("/commands/c10/feedback", {
            "title": "带图反馈",
            "description": f"复现见截图：\n\n![登录报错](itera://image/{image_id})",
            "user_role": "运营", "scenario": "登录", "expectation": "不报错",
            "image_ids": [image_id], "idempotency_key": "c10-with-image",
        })
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()["data"]
        self.assertEqual([image["id"] for image in data["images"]], [image_id])
        detail = self.client.get("/commands/c8/feedback", params={"feedback_no": data["feedback_no"]},
                                 headers={"Authorization": f"Bearer {AGENT_TOKEN}"})
        self.assertEqual(detail.status_code, 200, detail.text)
        self.assertEqual(detail.json()["data"]["images"][0]["id"], image_id)

    def test_c11_accepts_image_ids_and_base64(self):
        image_id = self._upload(key="c11-upload")
        response = self._post("/commands/c11/workitems", {
            "type": "BUG", "title": "兼容两种图片参数", "description": "描述",
            "domain": "测试域", "acceptance": "验收",
            "user_role": "测试", "scenario": "提交", "expectation": "成功",
            "image_ids": [image_id],
            "images": [{"filename": "legacy.png", "content_base64": PNG_BASE64}],
            "idempotency_key": "c11-both-image-ways",
        })
        self.assertEqual(response.status_code, 200, response.text)
        ids = [image["id"] for image in response.json()["data"]["images"]]
        self.assertIn(image_id, ids)
        self.assertEqual(len(ids), 2)

    def test_c4_attaches_image_to_new_item(self):
        image_id = self._upload(key="c4-upload")
        response = self._post("/commands/c4", {
            "iteration_no": ITERATION_NO,
            "type": "REQ", "title": "迭代内带图条目", "description": "描述",
            "image_ids": [image_id], "idempotency_key": "c4-with-image",
        })
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["data"]["item"]["images"][0]["id"], image_id)

    def test_attach_other_agent_staging_is_rejected(self):
        image_id = self._upload(token=OTHER_AGENT_TOKEN, key="other-upload")
        response = self._post("/commands/c10/feedback", {
            "title": "越权挂图", "description": "描述",
            "user_role": "测试", "scenario": "测试", "expectation": "测试",
            "image_ids": [image_id], "idempotency_key": "attach-other",
        })
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(response.json()["error"]["code"], "IMAGE_NOT_ATTACHABLE")

    def test_attach_cross_project_image_is_rejected(self):
        response = self._post("/commands/c10/feedback", {
            "title": "跨项目挂图", "description": "描述",
            "user_role": "测试", "scenario": "测试", "expectation": "测试",
            "image_ids": ["img_other_project"], "idempotency_key": "attach-cross-project",
        })
        self.assertEqual(response.status_code, 403, response.text)
        self.assertEqual(response.json()["error"]["code"], "PROJECT_MISMATCH")

    def test_attach_more_than_six_images_is_rejected(self):
        image_ids = [self._upload(key=f"many-{index}") for index in range(7)]
        response = self._post("/commands/c10/feedback", {
            "title": "超量挂图", "description": "描述",
            "user_role": "测试", "scenario": "测试", "expectation": "测试",
            "image_ids": image_ids, "idempotency_key": "attach-too-many",
        })
        self.assertEqual(response.status_code, 400, response.text)
        self.assertEqual(response.json()["error"]["code"], "TOO_MANY_IMAGES")


    def _draft_row(self, image_id):
        conn = connect()
        try:
            return conn.execute("SELECT * FROM images WHERE id = ?", (image_id,)).fetchone()
        finally:
            conn.close()

    def _age_image(self, image_id, created_at):
        conn = connect()
        try:
            conn.execute("UPDATE images SET created_at = ? WHERE id = ?", (created_at, image_id))
            conn.commit()
        finally:
            conn.close()

    # ---- C20 暂存图片清理 ----

    def test_expired_draft_image_cleanup_removes_original_and_thumb(self):
        image_id = self._upload(key="cleanup-expired")
        row = self._draft_row(image_id)
        folder = UPLOAD_DIR / PROJECT_KEY / "images"
        self.assertTrue((folder / row["file_name"]).exists())
        self.assertTrue((folder / row["thumb_name"]).exists())
        self._age_image(image_id, "2020-01-01T00:00:00Z")

        conn = connect()
        try:
            result = cleanup_expired_draft_images(conn)
            conn.commit()
            deleted_at = conn.execute(
                "SELECT deleted_at FROM images WHERE id = ?", (image_id,)
            ).fetchone()["deleted_at"]
        finally:
            conn.close()

        self.assertEqual(result["removed"], 1)
        self.assertIsNotNone(deleted_at)
        self.assertFalse((folder / row["file_name"]).exists())
        self.assertFalse((folder / row["thumb_name"]).exists())

    def test_unexpired_draft_image_is_kept(self):
        image_id = self._upload(key="cleanup-fresh")
        conn = connect()
        try:
            result = cleanup_expired_draft_images(conn)
            conn.commit()
            deleted_at = conn.execute(
                "SELECT deleted_at FROM images WHERE id = ?", (image_id,)
            ).fetchone()["deleted_at"]
        finally:
            conn.close()
        self.assertEqual(result["removed"], 0)
        self.assertIsNone(deleted_at)

    def test_attached_image_is_never_cleaned(self):
        image_id = self._upload(key="cleanup-attached")
        response = self._post("/commands/c11/workitems", {
            "type": "REQ", "title": "清理保护", "description": "描述",
            "domain": "测试域", "acceptance": "验收",
            "user_role": "测试", "scenario": "测试", "expectation": "测试",
            "image_ids": [image_id], "idempotency_key": "cleanup-attach",
        })
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self._draft_row(image_id)["owner_type"], "work_item")
        self._age_image(image_id, "2020-01-01T00:00:00Z")

        conn = connect()
        try:
            result = cleanup_expired_draft_images(conn)
            conn.commit()
            row = conn.execute("SELECT * FROM images WHERE id = ?", (image_id,)).fetchone()
        finally:
            conn.close()
        self.assertEqual(result["removed"], 0)
        self.assertIsNone(row["deleted_at"])
        self.assertTrue((UPLOAD_DIR / PROJECT_KEY / "images" / row["file_name"]).exists())


class AttachmentUpgradeTest(unittest.TestCase):
    """通用文件附件、暂存挂载、公开开关与下载安全契约。"""

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)

    def setUp(self):
        reset_db()

    def _post(self, path, payload):
        return self.client.post(path, json=payload, headers={"Authorization": f"Bearer {AGENT_TOKEN}"})

    def _web_upload(self, filename="shot.png", content=PNG_BASE64):
        response = self.client.post(
            f"/api/projects/{PROJECT_KEY}/images",
            json={"owner_type": "draft", "filename": filename, "content_base64": content},
            headers=WEB_HEADERS,
        )
        return response

    def _enable_public_upload(self):
        response = self.client.put(
            f"/api/projects/{PROJECT_KEY}/settings",
            json={"allow_public_attachment_upload": True},
            headers=WEB_HEADERS,
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertTrue(response.json()["data"]["allow_public_attachment_upload"])

    def _public_upload(self, filename="shot.png", content=PNG_BASE64, token=None):
        body = {"filename": filename, "content_base64": content}
        if token:
            body["upload_token"] = token
        return self.client.post(f"/api/public/f/{PROJECT_KEY}/attachments", json=body)

    def test_draft_upload_attached_by_body_reference(self):
        uploaded = self._web_upload()
        self.assertEqual(uploaded.status_code, 200, uploaded.text)
        image = uploaded.json()["data"]
        self.assertEqual(image["kind"], "image")
        created = self.client.post(
            f"/api/projects/{PROJECT_KEY}/feedback",
            json={
                "title": "网页粘贴截图",
                "description": f"复现见截图：\n\n![登录报错](itera://image/{image['id']})",
                "attachment_ids": [image["id"]],
            },
            headers=WEB_HEADERS,
        )
        self.assertEqual(created.status_code, 200, created.text)
        data = created.json()["data"]
        self.assertEqual([item["id"] for item in data["images"]], [image["id"]])
        detail = self.client.get(f"/api/feedback/{data['feedback_no']}", headers=WEB_HEADERS)
        self.assertEqual(detail.status_code, 200, detail.text)
        self.assertEqual(detail.json()["data"]["images"][0]["kind"], "image")

    def test_file_upload_download_headers_and_thumb_rejected(self):
        blob = base64.b64encode("2026-12-11 ERROR 连接超时\n".encode("utf-8")).decode()
        uploaded = self._web_upload("debug.log", blob)
        self.assertEqual(uploaded.status_code, 200, uploaded.text)
        attachment = uploaded.json()["data"]
        self.assertEqual(attachment["kind"], "file")
        self.assertFalse(attachment["is_image"])
        self.assertIsNone(attachment["signed_thumb_url"])
        download = self.client.get(f"/api/images/{attachment['id']}?download=1", headers=WEB_HEADERS)
        self.assertEqual(download.status_code, 200, download.text)
        self.assertIn("attachment", download.headers.get("content-disposition", ""))
        self.assertEqual(download.headers.get("x-content-type-options"), "nosniff")
        thumb = self.client.get(f"/api/images/{attachment['id']}/thumb", headers=WEB_HEADERS)
        self.assertEqual(thumb.status_code, 404, thumb.text)
        self.assertEqual(thumb.json()["error"]["code"], "NOT_AN_IMAGE")

    def test_reject_script_and_mismatched_extension(self):
        script = base64.b64encode(b"echo hacked").decode()
        rejected = self._web_upload("run.sh", script)
        self.assertEqual(rejected.status_code, 400, rejected.text)
        self.assertEqual(rejected.json()["error"]["code"], "INVALID_FILE_TYPE")
        bad_png = self._web_upload("fake.png", base64.b64encode(b"not a png").decode())
        self.assertEqual(bad_png.status_code, 400, bad_png.text)
        self.assertEqual(bad_png.json()["error"]["code"], "INVALID_FILE_TYPE")

    def test_public_upload_disabled_by_default_then_enabled(self):
        blocked = self._public_upload()
        self.assertEqual(blocked.status_code, 403, blocked.text)
        self.assertEqual(blocked.json()["error"]["code"], "PUBLIC_UPLOAD_DISABLED")
        legacy = self.client.post(f"/api/public/f/{PROJECT_KEY}", json={
            "title": "关闭上传后的旧截图参数", "description": "描述",
            "screenshots": [{"filename": "a.png", "content_base64": PNG_BASE64}],
        })
        self.assertEqual(legacy.status_code, 403, legacy.text)
        self.assertEqual(legacy.json()["error"]["code"], "PUBLIC_UPLOAD_DISABLED")
        self._enable_public_upload()
        uploaded = self._public_upload("log.txt", base64.b64encode(b"public log").decode())
        self.assertEqual(uploaded.status_code, 200, uploaded.text)
        body = uploaded.json()["data"]
        token = body["upload_token"]
        attachment = body["attachment"]
        self.assertEqual(attachment["kind"], "file")
        submitted = self.client.post(f"/api/public/f/{PROJECT_KEY}", json={
            "title": "公开反馈带附件",
            "description": f"日志见附件：\n\n[debug.log](itera://file/{attachment['id']})",
            "upload_token": token,
            "attachment_ids": [attachment["id"]],
        })
        self.assertEqual(submitted.status_code, 200, submitted.text)
        self.assertEqual([item["id"] for item in submitted.json()["data"]["images"]], [attachment["id"]])

    def test_public_upload_token_isolation_and_limit(self):
        self._enable_public_upload()
        first = self._public_upload()
        self.assertEqual(first.status_code, 200, first.text)
        token_a = first.json()["data"]["upload_token"]
        image_a = first.json()["data"]["attachment"]["id"]
        second = self._public_upload()
        token_b = second.json()["data"]["upload_token"]
        self.assertNotEqual(token_a, token_b)
        isolated = self.client.post(f"/api/public/f/{PROJECT_KEY}", json={
            "title": "跨令牌引用应被忽略",
            "description": f"![偷用](itera://image/{image_a})",
            "upload_token": token_b,
        })
        self.assertEqual(isolated.status_code, 200, isolated.text)
        self.assertEqual(isolated.json()["data"]["images"], [])
        for index in range(5):
            more = self._public_upload(token=token_a)
            self.assertEqual(more.status_code, 200, more.text)
        overflow = self._public_upload(token=token_a)
        self.assertEqual(overflow.status_code, 400, overflow.text)
        self.assertEqual(overflow.json()["error"]["code"], "TOO_MANY_IMAGES")

    def test_c20_upload_file_and_attachment_ids(self):
        blob = base64.b64encode("trace line\n".encode("utf-8")).decode()
        response = self._post("/commands/c20", {
            "filename": "trace.log", "content_base64": blob, "idempotency_key": "c20-file",
        })
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()["data"]
        self.assertEqual(data["kind"], "file")
        self.assertEqual(data["file_id"], data["image_id"])
        item = self._post("/commands/c11/workitems", {
            "type": "BUG", "title": "带日志附件", "description": "见附件",
            "domain": "测试域", "acceptance": "验收",
            "user_role": "测试", "scenario": "提交", "expectation": "成功",
            "attachment_ids": [data["file_id"]], "idempotency_key": "c11-attachment-ids",
        })
        self.assertEqual(item.status_code, 200, item.text)
        attachments = item.json()["data"]["images"]
        self.assertEqual([entry["id"] for entry in attachments], [data["file_id"]])
        self.assertEqual(attachments[0]["kind"], "file")
        rejected = self._post("/commands/c20", {
            "filename": "evil.sh", "content_base64": base64.b64encode(b"rm -rf /").decode(),
            "idempotency_key": "c20-script",
        })
        self.assertEqual(rejected.status_code, 400, rejected.text)
        self.assertEqual(rejected.json()["error"]["code"], "INVALID_FILE_TYPE")


class ImageOwnerTypeMigrationTest(unittest.TestCase):
    def test_old_images_table_is_rebuilt_with_draft(self):
        from app.database import _migrate_image_owner_types

        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        conn.execute(
            "CREATE TABLE images (id TEXT PRIMARY KEY, project_id INTEGER NOT NULL, "
            "owner_type TEXT NOT NULL CHECK(owner_type IN ('feedback', 'work_item', 'iteration', 'report')), "
            "owner_no TEXT NOT NULL, file_name TEXT NOT NULL, thumb_name TEXT NOT NULL, mime TEXT NOT NULL, "
            "width INTEGER NOT NULL, height INTEGER NOT NULL, size INTEGER NOT NULL, created_by INTEGER, "
            "created_at TEXT NOT NULL, deleted_at TEXT)"
        )
        conn.execute(
            "CREATE INDEX idx_images_owner ON images(project_id, owner_type, owner_no, deleted_at)"
        )
        conn.execute(
            "INSERT INTO images(id, project_id, owner_type, owner_no, file_name, thumb_name, mime, width, "
            "height, size, created_by, created_at, deleted_at) "
            "VALUES('img_old', 1, 'feedback', 'FB-1', 'a.png', 'a_thumb.png', 'image/png', "
            "1, 1, 68, NULL, '2026-12-11T00:00:00Z', NULL)"
        )
        _migrate_image_owner_types(conn)
        table_sql = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'images'"
        ).fetchone()["sql"]
        self.assertIn("'draft'", table_sql)
        self.assertEqual(conn.execute("SELECT COUNT(*) AS n FROM images").fetchone()["n"], 1)
        conn.execute(
            "INSERT INTO images(id, project_id, owner_type, owner_no, file_name, thumb_name, mime, width, "
            "height, size, created_by, created_at, deleted_at) "
            "VALUES('img_draft', 1, 'draft', 'agt_x', 'b.png', 'b_thumb.png', 'image/png', "
            "1, 1, 68, NULL, '2026-12-11T00:00:00Z', NULL)"
        )
        indexes = {
            row["name"]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'index' AND tbl_name = 'images'"
            ).fetchall()
        }
        self.assertIn("idx_images_owner", indexes)
        self.assertIn("idx_images_project", indexes)
        conn.close()

    def test_old_images_table_gains_attachment_columns(self):
        from app.database import _migrate_attachment_columns

        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        conn.execute(
            "CREATE TABLE images (id TEXT PRIMARY KEY, project_id INTEGER NOT NULL, "
            "owner_type TEXT NOT NULL CHECK(owner_type IN ('feedback', 'work_item', 'iteration', 'report', 'draft')), "
            "owner_no TEXT NOT NULL, file_name TEXT NOT NULL, thumb_name TEXT NOT NULL, mime TEXT NOT NULL, "
            "width INTEGER NOT NULL, height INTEGER NOT NULL, size INTEGER NOT NULL, created_by INTEGER, "
            "created_at TEXT NOT NULL, deleted_at TEXT)"
        )
        conn.execute(
            "INSERT INTO images VALUES('img_legacy', 1, 'feedback', 'FB-1', 'a.png', 'a_thumb.jpg', 'image/png', "
            "1, 1, 68, NULL, '2026-12-11T00:00:00Z', NULL)"
        )
        _migrate_attachment_columns(conn)
        columns = {row["name"] for row in conn.execute("PRAGMA table_info(images)")}
        self.assertIn("kind", columns)
        self.assertIn("original_name", columns)
        row = conn.execute("SELECT kind, original_name FROM images WHERE id = 'img_legacy'").fetchone()
        self.assertEqual(row["kind"], "image")
        self.assertEqual(row["original_name"], "")
        conn.close()


class FrontendStaticTest(unittest.TestCase):
    def test_app_js_exposes_pool_markdown_and_image_guard(self):
        source = (ROOT / "frontend" / "assets" / "app.js").read_text(encoding="utf-8")
        for token in (
            "function renderPoolMarkdown",
            "itera:\\/\\/image\\/",
            "SAFE_IMAGE_SRC",
            "MARKDOWN_ALLOWED_URI",
            "function bindMarkdownPreview",
            'maxlength="20000"',
            "MARKDOWN_FIELD_HINT",
        ):
            self.assertIn(token, source)
        self.assertIn("renderPoolMarkdown(fb.description, fb.images, { interactive: canWrite })", source)
        self.assertIn("renderPoolMarkdown(item.acceptance", source)

    def test_public_feedback_maxlength_aligned(self):
        source = (ROOT / "frontend" / "public-feedback.html").read_text(encoding="utf-8")
        self.assertIn('id="fb-title" maxlength="200"', source)
        self.assertIn('id="fb-desc" maxlength="20000"', source)

    def test_editor_and_attachment_static_contract(self):
        app_js = (ROOT / "frontend" / "assets" / "app.js").read_text(encoding="utf-8")
        for token in (
            "window.toastui.Editor",
            "addImageBlobHook",
            "attachmentStorageMarkdown",
            "attachmentDisplayMarkdown",
            "attachmentHistoryHtml",
            "data-md-editor",
            "allow_public_attachment_upload",
            "editorAttachmentIds",
            "itera://${bang ? 'image' : 'file'}",
        ):
            self.assertIn(token, app_js)
        page = (ROOT / "frontend" / "public-feedback.html").read_text(encoding="utf-8")
        for token in ("toastui-editor-all.min.js", "fb-upload-field", "upload_token", "/attachments"):
            self.assertIn(token, page)
        index = (ROOT / "frontend" / "index.html").read_text(encoding="utf-8")
        self.assertIn("toastui-editor-all.min.js", index)
        self.assertIn("toastui-editor.min.css", index)
        vendor = ROOT / "frontend" / "assets" / "vendor"
        self.assertTrue((vendor / "toastui-editor-all.min.js").exists())
        self.assertTrue((vendor / "toastui-editor.min.css").exists())

    def test_write_refresh_contract(self):
        app_js = (ROOT / "frontend" / "assets" / "app.js").read_text(encoding="utf-8")
        for token in (
            "cache: 'no-store'",
            "destroyMarkdownEditors",
            "poolListRequestSeq",
            "detailRequestSeq",
            "async function afterWrite(",
            "async function refreshCurrentView(",
            "currentPoolListView(",
            "window.scrollY",
            "visibilitychange",
            "afterWrite({ detail: () => openItem(item.item_no) })",
            "afterWrite({ detail: () => openFeedback(fb.feedback_no) })",
        ):
            self.assertIn(token, app_js)
        # 写后刷新必须收敛到唯一入口，避免各调用点各自拼接刷新逻辑。
        self.assertNotIn("refreshAfterWrite(", app_js)
        self.assertNotIn("refreshPoolAfterWrite", app_js)
        self.assertNotIn("refreshPoolAfterWrite(", app_js)
        self.assertGreaterEqual(app_js.count("await afterWrite("), 45)

    def test_history_attachment_lightbox_binds_on_click(self):
        """历史附件缩略图必须在点击时才开灯箱，不能在挂载阶段自动弹出（FB-itera-0005）。"""
        app_js = (ROOT / "frontend" / "assets" / "app.js").read_text(encoding="utf-8")
        start = app_js.index("function bindAttachmentHistory(")
        end = app_js.index("\nfunction ", start + 1)
        body = app_js[start:end]
        # 必须用 click 监听包裹；旧缺陷是 forEach 内直接调用 openLightbox（挂载即弹窗）。
        self.assertIn("button.addEventListener('click'", body)
        click_pos = body.index("button.addEventListener('click'")
        light_pos = body.index("openLightbox(")
        self.assertLess(click_pos, light_pos)


if __name__ == "__main__":
    unittest.main()
