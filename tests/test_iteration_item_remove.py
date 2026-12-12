"""迭代条目移出：人工（网页）软提示与 Agent（C18）强制重交的契约测试。

运行：python tests/test_iteration_item_remove.py
使用临时数据库与临时上传目录，不触碰 storage/ 下的真实数据。

覆盖：
- 已提交完成报告后，人工移出仍允许；只写 report_removal_log（source=HUMAN），不改 report_needs_resubmit。
- 人工移出「不在报告里的临时条目」不会把报告判为过期（软提示、不阻断）。
- Agent 通道 C18 移出会置 report_needs_resubmit=1，report_state 判定过期并可阻断 CONFIRM。
- 终态迭代（研发完成/已发布/已中止）与已完成条目仍拒绝移出。
- 审计动作 iteration_item_remove 记录来源（HUMAN / AGENT）。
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
WORK = Path(tempfile.mkdtemp(prefix="itera-item-remove-"))
os.environ["ITERA_DATA_DIR"] = str(WORK)
os.environ["ITERA_DB_PATH"] = str(WORK / "itera.db")
os.environ["ITERA_UPLOAD_DIR"] = str(WORK / "uploads")
os.environ["ITERA_IMAGE_SIGNING_KEY_PATH"] = str(WORK / ".image-signing-key")
sys.path.insert(0, str(ROOT / "backend"))

from fastapi.testclient import TestClient  # noqa: E402

from app.database import connect  # noqa: E402
from app.main import app  # noqa: E402
from app.services.iterations import report_state  # noqa: E402

PROJECT_KEY = "itera-remove"
ITERATION_NO = "IT-itera-remove-0001"
FULL_ROLES = ["project_admin", "requirement_admin", "reviewer", "executor"]

WEB_TOKEN = "sess_remove_web"
AGENT_ID = "agt_remove"
AGENT_TOKEN = f"{AGENT_ID}.test-secret"


def _now() -> str:
    return "2026-12-10T00:00:00+00:00"


def reset_db(iteration_status: str = "IN_EXECUTION", done_item: bool = False) -> None:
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
            "VALUES('web_admin', 'x', '网页管理员', 1, ?)",
            (now,),
        ).lastrowid
        conn.execute(
            "INSERT INTO sessions(token, account_id, created_at, expires_at) VALUES(?, ?, ?, ?)",
            (WEB_TOKEN, account_id, now, "2099-01-01T00:00:00+00:00"),
        )
        owner_id = conn.execute(
            "INSERT INTO members(project_id, kind, name, account_id, roles, active, joined_at, created_at) "
            "VALUES(?, 'human', '负责人', ?, ?, 1, ?, ?)",
            (project_id, account_id, json.dumps(FULL_ROLES), now, now),
        ).lastrowid
        conn.execute(
            "INSERT INTO members(project_id, kind, name, owner_member_id, client_id, secret_hash, roles, "
            "active, joined_at, created_at) VALUES(?, 'agent', '执行 Agent', ?, ?, ?, ?, 1, ?, ?)",
            (project_id, owner_id, AGENT_ID,
             hashlib.sha256("test-secret".encode()).hexdigest(),
             json.dumps(["agent_member", *FULL_ROLES]), now, now),
        )
        report = json.dumps({
            "markdown": "# 完成报告\n\n## 新增\n\nx\n\n## 修复\n\nx\n\n## 调整\n\nx",
            "draft": True,
            "submitted_at": now,
            "items_diff": [{"item_no": "WI-remove-0002", "diff": "CONSISTENT",
                            "source_change_fields": []}],
        })
        iteration_id = conn.execute(
            "INSERT INTO iterations(project_id, iteration_no, seq, status, creation_path, strategy_version, "
            "executor_member_id, executor_owner_member_id, stage, completion_report, created_at, updated_at) "
            "VALUES(?, ?, 1, ?, 'AGENT_DRAFT', 1, ?, ?, 'IN_DEV', ?, ?, ?)",
            (project_id, ITERATION_NO, iteration_status, owner_id, owner_id, report, now, now),
        ).lastrowid
        # WI-0002 在报告内；WI-0003 是报告提交后临时加入，不在报告内。
        for seq, item_no, is_extra, diff, status in (
            (1, "WI-remove-0002", 1, "CONSISTENT", "SCHEDULED"),
            (2, "WI-remove-0003", 0, None, "DONE" if done_item else "SCHEDULED"),
        ):
            item_id = conn.execute(
                "INSERT INTO work_items(project_id, item_no, seq, type, title, description, status, source, "
                "iteration_id, created_at, updated_at) VALUES(?, ?, ?, 'REQ', ?, '描述', ?, 'AGENT', ?, ?, ?)",
                (project_id, item_no, seq, item_no, status, iteration_id, now, now),
            ).lastrowid
            conn.execute(
                "INSERT INTO iteration_items(iteration_id, item_no, is_extra, impl_diff, added_at) "
                "VALUES(?, ?, ?, ?, ?)",
                (iteration_id, item_no, is_extra, diff, now),
            )
        conn.commit()
        conn.execute("PRAGMA foreign_keys = ON")
    finally:
        conn.close()


def _iteration_row():
    conn = connect()
    try:
        return conn.execute("SELECT * FROM iterations WHERE iteration_no = ?", (ITERATION_NO,)).fetchone()
    finally:
        conn.close()


def _audit(action: str):
    conn = connect()
    try:
        return conn.execute(
            "SELECT * FROM audit_logs WHERE action = ? ORDER BY id DESC LIMIT 1", (action,)
        ).fetchone()
    finally:
        conn.close()


class IterationItemRemoveTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)

    def _web_remove(self, item_no="WI-remove-0003"):
        return self.client.post(
            f"/api/iterations/{ITERATION_NO}/items/{item_no}/remove",
            json={"reason": "冒烟清理"},
            headers={"Authorization": f"Bearer {WEB_TOKEN}", "X-Project-Key": PROJECT_KEY},
        )

    def _agent_remove(self, item_no="WI-remove-0002"):
        return self.client.post(
            "/commands/c18",
            json={"iteration_no": ITERATION_NO, "item_no": item_no,
                  "reason": "冒烟清理", "idempotency_key": f"rm-{item_no}"},
            headers={"Authorization": f"Bearer {AGENT_TOKEN}"},
        )

    def test_manual_remove_soft_warning_no_forced_resubmit(self):
        reset_db()
        response = self._web_remove("WI-remove-0003")
        self.assertEqual(response.status_code, 200, response.text)
        report_meta = response.json()["data"]["report_meta"]
        self.assertTrue(report_meta["scope_removal_warning"])
        self.assertFalse(report_meta["stale"])
        self.assertFalse(report_meta["resubmit_required"])
        row = _iteration_row()
        self.assertEqual(row["report_needs_resubmit"], 0)
        log = json.loads(row["report_removal_log"])
        self.assertEqual(log[-1]["item_no"], "WI-remove-0003")
        self.assertEqual(log[-1]["source"], "HUMAN")
        audit_row = _audit("iteration_item_remove")
        self.assertIn('"HUMAN"', audit_row["after_value"])
        state = report_state(connect(), _iteration_row())
        self.assertFalse(state["stale"])
        self.assertTrue(state["scope_removal_after_report"])

    def test_agent_remove_forces_resubmit(self):
        reset_db()
        response = self._agent_remove("WI-remove-0002")
        self.assertEqual(response.status_code, 200, response.text)
        row = _iteration_row()
        self.assertEqual(row["report_needs_resubmit"], 1)
        log = json.loads(row["report_removal_log"])
        self.assertEqual(log[-1]["source"], "AGENT")
        state = report_state(connect(), row)
        self.assertTrue(state["stale"])
        self.assertIn("重新提交完成报告", state["stale_reason"])
        audit_row = _audit("iteration_item_remove")
        self.assertIn('"AGENT"', audit_row["after_value"])

    def test_terminal_iteration_rejects_removal(self):
        for status in ("DEV_DONE", "RELEASED", "ABORTED"):
            reset_db(iteration_status=status)
            response = self._agent_remove("WI-remove-0002")
            self.assertEqual(response.status_code, 409, f"{status}: {response.text}")
            self.assertEqual(response.json()["error"]["code"], "ITERATION_CLOSED")

    def test_done_item_rejects_removal(self):
        reset_db(done_item=True)
        response = self._web_remove("WI-remove-0003")
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(response.json()["error"]["code"], "WORK_ITEM_LOCKED")


if __name__ == "__main__":
    unittest.main()
