"""「功能域」「验收口径」按提交通道区分必填（WI-itera-0121，1.16.1）。

- 自然人在页面新建/编辑条目：两项留空可正常保存，页面不出现必填拦截；
- Agent 经 C11 提交条目：两项必填，缺失返回字段级校验错误并说明是 Agent 通道必填。

运行：python -m pytest tests/test_item_channel_required.py
使用临时数据库，不触碰 storage/ 下的真实数据。
"""

from __future__ import annotations

import hashlib
import json
import os
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORK = Path(tempfile.mkdtemp(prefix="itera-item-channel-"))
os.environ["ITERA_DATA_DIR"] = str(WORK)
os.environ["ITERA_DB_PATH"] = str(WORK / "itera.db")
os.environ["ITERA_UPLOAD_DIR"] = str(WORK / "uploads")
os.environ["ITERA_IMAGE_SIGNING_KEY_PATH"] = str(WORK / ".image-signing-key")
sys.path.insert(0, str(ROOT / "backend"))

from fastapi.testclient import TestClient  # noqa: E402

from app.database import connect  # noqa: E402
from app.main import app  # noqa: E402

PROJECT_KEY = "itera-item-channel"
FULL_ROLES = ["project_admin", "requirement_admin", "reviewer", "executor"]

AGENT_ID = "agt_item_channel"
AGENT_TOKEN = f"{AGENT_ID}.test-secret"
WEB_TOKEN = "sess_item_channel"
WEB_HEADERS = {"Authorization": f"Bearer {WEB_TOKEN}", "X-Project-Key": PROJECT_KEY}
APP_JS = ROOT / "frontend" / "assets" / "app.js"


def _now() -> str:
    return "2026-12-15T00:00:00+00:00"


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
        conn.execute(
            "INSERT INTO members(project_id, kind, name, owner_member_id, client_id, secret_hash, roles, "
            "active, joined_at, created_at) VALUES(?, 'agent', ?, ?, ?, ?, ?, 1, ?, ?)",
            (project_id, AGENT_ID, owner_id, AGENT_ID,
             hashlib.sha256("test-secret".encode()).hexdigest(),
             json.dumps(["agent_member", *FULL_ROLES]), now, now),
        )
        conn.commit()
        conn.execute("PRAGMA foreign_keys = ON")
    finally:
        conn.close()


class ItemChannelRequiredTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)

    def setUp(self):
        reset_db()

    def _web_create(self, **overrides):
        body = {"type": "REQ", "title": "页面条目", "description": "描述", "domain": "", "acceptance": ""}
        body.update(overrides)
        return self.client.post(f"/api/projects/{PROJECT_KEY}/work-items", json=body, headers=WEB_HEADERS)

    def _c11(self, **overrides):
        body = {
            "type": "REQ", "title": "Agent 条目", "description": "描述",
            "user_role": "运营", "scenario": "登记需求", "expectation": "两项留空也能保存",
            "domain": "需求池", "acceptance": "两项留空可保存",
            "idempotency_key": "c11-item-channel",
        }
        body.update(overrides)
        for key in [key for key, value in body.items() if value is None]:
            body.pop(key)
        return self.client.post(
            "/commands/c11/workitems", json=body,
            headers={"Authorization": f"Bearer {AGENT_TOKEN}"},
        )

    # 验收 1：页面新建两项留空可保存
    def test_human_create_allows_blank_domain_and_acceptance(self):
        response = self._web_create()
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()["data"]
        self.assertEqual(data["status"], "PENDING")
        self.assertEqual(data["domain"], "")
        self.assertEqual(data["acceptance"], "")

    # 验收 2：页面编辑清空两项可保存
    def test_human_edit_allows_clearing_domain_and_acceptance(self):
        created = self._web_create(domain="原功能域", acceptance="原验收口径")
        self.assertEqual(created.status_code, 200, created.text)
        item_no = created.json()["data"]["item_no"]
        response = self.client.patch(
            f"/api/work-items/{item_no}", json={"domain": "", "acceptance": ""}, headers=WEB_HEADERS,
        )
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()["data"]
        self.assertEqual(data["domain"], "")
        self.assertEqual(data["acceptance"], "")

    # 验收 3：Agent 两项均缺失，错误同时定位两个字段
    def test_agent_both_missing_reports_both_fields(self):
        response = self._c11(domain=None, acceptance=None)
        self.assertEqual(response.status_code, 400, response.text)
        error = response.json()["error"]
        self.assertEqual(error["code"], "MISSING_FIELDS")
        self.assertIn("功能域", error["message"])
        self.assertIn("验收口径", error["message"])
        self.assertIn("Agent 通道必填", error["message"])
        self.assertEqual(error["details"]["missing"], ["domain", "acceptance"])
        self.assertEqual(
            [field["field"] for field in error["details"]["fields"]], ["domain", "acceptance"],
        )

    # 验收 4：Agent 仅缺一项，只定位缺失字段
    def test_agent_missing_domain_only(self):
        response = self._c11(domain=None)
        self.assertEqual(response.status_code, 400, response.text)
        error = response.json()["error"]
        self.assertEqual(error["details"]["missing"], ["domain"])
        self.assertIn("功能域为 Agent 通道必填", error["message"])
        self.assertNotIn("验收口径", error["message"])

    def test_agent_missing_acceptance_only(self):
        response = self._c11(acceptance=None)
        self.assertEqual(response.status_code, 400, response.text)
        error = response.json()["error"]
        self.assertEqual(error["details"]["missing"], ["acceptance"])
        self.assertIn("验收口径为 Agent 通道必填", error["message"])
        self.assertNotIn("功能域", error["message"])

    # 验收 5：Agent 两项齐全提交成功，详情正确回显
    def test_agent_both_filled_succeeds_and_echoes_fields(self):
        response = self._c11()
        self.assertEqual(response.status_code, 200, response.text)
        item_no = response.json()["data"]["item_no"]
        detail = self.client.get(
            f"/api/work-items/{item_no}",
            headers={"Authorization": f"Bearer {AGENT_TOKEN}", "X-Project-Key": PROJECT_KEY},
        )
        self.assertEqual(detail.status_code, 200, detail.text)
        data = detail.json()["data"]
        self.assertEqual(data["status"], "PENDING")
        self.assertEqual(data["domain"], "需求池")
        self.assertEqual(data["acceptance"], "两项留空可保存")

    # 页面表单不再设置必填标记与拦截
    def test_page_forms_do_not_block_blank_fields(self):
        source = APP_JS.read_text(encoding="utf-8")
        start = source.index("function openCreateItem()")
        create = source[start:source.index("function openMergeItem(", start)]
        self.assertIn('<label>功能域</label>', create)
        self.assertIn('<label>验收口径</label>', create)
        self.assertNotIn('<label>功能域<span class="req">', create)
        self.assertNotIn('<label>验收口径<span class="req">', create)
        self.assertIn("if (!body.title || !body.description)", create)
        self.assertNotIn("!body.domain || !body.acceptance", create)

        start = source.index("function openEditItem(item)")
        edit = source[start:source.index("function openEditFeedback(", start)]
        self.assertNotIn('<label>功能域<span class="req">', edit)
        self.assertNotIn('<label>验收口径<span class="req">', edit)


if __name__ == "__main__":
    unittest.main()
