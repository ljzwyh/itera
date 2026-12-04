"""C4 完成报告与记忆评估契约测试。

运行：python tests/test_c4_memory_review.py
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
WORK = Path(tempfile.mkdtemp(prefix="itera-c4-review-"))
os.environ["ITERA_DATA_DIR"] = str(WORK)
os.environ["ITERA_DB_PATH"] = str(WORK / "itera.db")
os.environ["ITERA_UPLOAD_DIR"] = str(WORK / "uploads")
os.environ["ITERA_IMAGE_SIGNING_KEY_PATH"] = str(WORK / ".image-signing-key")
sys.path.insert(0, str(ROOT / "backend"))

from fastapi.testclient import TestClient  # noqa: E402

from app.database import connect  # noqa: E402
from app.main import app  # noqa: E402

CLIENT_ID = "agt_test_c4"
SECRET = "test-secret"
TOKEN = f"{CLIENT_ID}.{SECRET}"
ITERATION_NO = "IT-test-0001"
ITEM_NO = "REQ-test-0001"
MEMORY_NO = "MEM-test-0001"

REPORT = """# 迭代概述
契约测试草稿。
# 范围与条目清单
REQ-test-0001
# 产品设计
无。
# 技术实现
无。
# 测试与验收
自动化测试。
# 遗留与风险
无。
"""


def _now() -> str:
    return "2026-12-04T00:00:00+00:00"


def reset_db() -> None:
    conn = connect()
    try:
        conn.execute("PRAGMA foreign_keys = OFF")
        for table in (
            "iteration_memory_reviews", "iteration_items", "iterations", "project_memories",
            "idempotency_keys", "audit_logs", "notifications", "images", "evaluations",
            "work_items", "members", "projects", "strategy_versions", "project_overviews",
            "sessions", "accounts",
        ):
            conn.execute(f"DELETE FROM {table}")
        now = _now()
        conn.execute(
            "INSERT INTO projects(project_key, name, timezone, item_limit, min_fill, created_at) "
            "VALUES('itera-test', 'itera-test', 'Asia/Shanghai', 16, 5, ?)",
            (now,),
        )
        project_id = conn.execute("SELECT id FROM projects WHERE project_key = 'itera-test'").fetchone()["id"]
        owner_id = conn.execute(
            "INSERT INTO members(project_id, kind, name, roles, active, joined_at, created_at) "
            "VALUES(?, 'human', '测试负责人', ?, 1, ?, ?)",
            (project_id, json.dumps(["executor"]), now, now),
        ).lastrowid
        agent_id = conn.execute(
            "INSERT INTO members(project_id, kind, name, owner_member_id, client_id, secret_hash, roles, "
            "active, joined_at, created_at) VALUES(?, 'agent', '测试 Agent', ?, ?, ?, ?, 1, ?, ?)",
            (project_id, owner_id, CLIENT_ID, hashlib.sha256(SECRET.encode()).hexdigest(),
             json.dumps(["agent_member", "executor"]), now, now),
        ).lastrowid
        iteration_id = conn.execute(
            "INSERT INTO iterations(project_id, iteration_no, seq, status, creation_path, "
            "executor_member_id, executor_owner_member_id, responsible_member_id, started_at, "
            "created_by, created_at, updated_at) "
            "VALUES(?, ?, 1, 'IN_EXECUTION', 'MANUAL', ?, ?, ?, ?, ?, ?, ?)",
            (project_id, ITERATION_NO, agent_id, owner_id, owner_id, now, agent_id, now, now),
        ).lastrowid
        conn.execute(
            "INSERT INTO work_items(project_id, item_no, seq, type, title, description, domain, "
            "status, source, iteration_id, created_at, updated_at) "
            "VALUES(?, ?, 1, 'REQ', '测试条目', '描述', '测试域', 'SCHEDULED', 'MEMBER', ?, ?, ?)",
            (project_id, ITEM_NO, iteration_id, now, now),
        )
        conn.execute(
            "INSERT INTO iteration_items(iteration_id, item_no, position, added_at) VALUES(?, ?, 1, ?)",
            (iteration_id, ITEM_NO, now),
        )
        conn.execute(
            "INSERT INTO project_memories(project_id, memory_no, seq, kind, content, author_member_id, "
            "author_owner_member_id, status, created_at, updated_at) "
            "VALUES(?, ?, 1, 'lesson', '测试记忆', ?, ?, 'active', ?, ?)",
            (project_id, MEMORY_NO, agent_id, owner_id, now, now),
        )
        conn.commit()
        conn.execute("PRAGMA foreign_keys = ON")
    finally:
        conn.close()


def submit_payload(**overrides) -> dict:
    body = {
        "iteration_no": ITERATION_NO,
        "report_markdown": REPORT,
        "items_diff": [{"item_no": ITEM_NO, "diff": "一致", "note": ""}],
        "release_note": {"add": [], "fix": [], "adjust": []},
        "memory_review": {"decision": "SKIPPED", "memory_nos": [], "reason": "本轮无需更新"},
        "idempotency_key": "k-default",
    }
    body.update(overrides)
    return body


class C4MemoryReviewTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)
        cls.headers = {"Authorization": f"Bearer {TOKEN}"}

    def setUp(self):
        reset_db()

    def _submit(self, **overrides):
        return self.client.post("/commands/c4/submit-report", json=submit_payload(**overrides),
                                headers=self.headers)

    def _db(self):
        return connect()

    def _assert_not_persisted(self):
        conn = self._db()
        try:
            report = conn.execute("SELECT completion_report FROM iterations WHERE iteration_no = ?",
                                  (ITERATION_NO,)).fetchone()["completion_report"]
            reviews = conn.execute("SELECT COUNT(*) AS n FROM iteration_memory_reviews").fetchone()["n"]
            self.assertIsNone(report)
            self.assertEqual(reviews, 0)
        finally:
            conn.close()

    def test_missing_memory_review_rejected_and_not_persisted(self):
        response = self._submit(memory_review=None)
        self.assertEqual(response.status_code, 400, response.text)
        self.assertEqual(response.json()["error"]["code"], "MEMORY_REVIEW_REQUIRED")
        self._assert_not_persisted()

    def test_updated_review_persisted_with_report(self):
        response = self._submit(
            idempotency_key="k-updated",
            memory_review={"decision": "UPDATED", "memory_nos": [MEMORY_NO], "reason": ""},
        )
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()["data"]
        self.assertEqual(data["memory_review"]["stage"], "SUBMIT_REPORT")
        self.assertEqual(data["memory_review"]["status"], "UPDATED")
        self.assertFalse(data["memory_review"]["required"])
        self.assertTrue(data["draft"])
        conn = self._db()
        try:
            review = conn.execute("SELECT decision, memory_nos FROM iteration_memory_reviews").fetchone()
            self.assertEqual(review["decision"], "UPDATED")
            self.assertEqual(json.loads(review["memory_nos"]), [MEMORY_NO])
            report = conn.execute("SELECT completion_report FROM iterations WHERE iteration_no = ?",
                                  (ITERATION_NO,)).fetchone()["completion_report"]
            self.assertIsNotNone(report)
        finally:
            conn.close()

    def test_skipped_requires_reason(self):
        rejected = self._submit(
            idempotency_key="k-skip-no-reason",
            memory_review={"decision": "SKIPPED", "memory_nos": [], "reason": ""},
        )
        self.assertEqual(rejected.status_code, 400, rejected.text)
        self.assertEqual(rejected.json()["error"]["code"], "MEMORY_REVIEW_REASON_REQUIRED")
        self._assert_not_persisted()

        accepted = self._submit(
            idempotency_key="k-skip-reason",
            memory_review={"decision": "SKIPPED", "memory_nos": [], "reason": "本轮无需更新"},
        )
        self.assertEqual(accepted.status_code, 200, accepted.text)
        self.assertEqual(accepted.json()["data"]["memory_review"]["status"], "SKIPPED")

    def test_idempotent_replay(self):
        first = self._submit(idempotency_key="k-idem",
                             memory_review={"decision": "UPDATED",
                                            "memory_nos": [MEMORY_NO], "reason": ""})
        second = self._submit(idempotency_key="k-idem",
                              memory_review={"decision": "UPDATED",
                                             "memory_nos": [MEMORY_NO], "reason": ""})
        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(second.status_code, 200, second.text)
        self.assertTrue(second.json()["replayed"])
        self.assertEqual(first.json()["data"], second.json()["data"])
        conn = self._db()
        try:
            reviews = conn.execute("SELECT COUNT(*) AS n FROM iteration_memory_reviews").fetchone()["n"]
            self.assertEqual(reviews, 1)
        finally:
            conn.close()

    def test_confirm_rejects_missing_review_and_accepts_after_backfill(self):
        submitted = self._submit(idempotency_key="k-confirm-seed",
                                 memory_review={"decision": "UPDATED",
                                                "memory_nos": [MEMORY_NO], "reason": ""})
        self.assertEqual(submitted.status_code, 200, submitted.text)
        conn = self._db()
        try:
            conn.execute("DELETE FROM iteration_memory_reviews")
            conn.commit()
        finally:
            conn.close()
        confirm_body = {"iteration_no": ITERATION_NO, "owner_confirmed": True,
                        "owner_confirmation_note": "测试确认", "idempotency_key": "k-confirm"}
        blocked = self.client.post("/commands/c4/confirm", json=confirm_body, headers=self.headers)
        self.assertEqual(blocked.status_code, 409, blocked.text)
        self.assertEqual(blocked.json()["error"]["code"], "MEMORY_REVIEW_REQUIRED")

        backfill = self.client.post("/commands/c7", json={
            "action": "EVALUATE", "iteration_no": ITERATION_NO,
            "decision": "SKIPPED", "reason": "历史数据补录",
            "idempotency_key": "k-backfill",
        }, headers=self.headers)
        self.assertEqual(backfill.status_code, 200, backfill.text)

        confirm_body["idempotency_key"] = "k-confirm-2"
        confirmed = self.client.post("/commands/c4/confirm", json=confirm_body, headers=self.headers)
        self.assertEqual(confirmed.status_code, 200, confirmed.text)
        self.assertEqual(confirmed.json()["data"]["memory_review"]["status"], "SKIPPED")

    def test_historical_released_iteration_unaffected(self):
        conn = self._db()
        try:
            project_id = conn.execute("SELECT id FROM projects WHERE project_key = 'itera-test'").fetchone()["id"]
            owner_id = conn.execute("SELECT id FROM members WHERE kind = 'human'").fetchone()["id"]
            agent_id = conn.execute("SELECT id FROM members WHERE kind = 'agent'").fetchone()["id"]
            conn.execute(
                "INSERT INTO iterations(project_id, iteration_no, seq, status, creation_path, "
                "executor_member_id, executor_owner_member_id, responsible_member_id, created_at, updated_at) "
                "VALUES(?, 'IT-test-historical', 2, 'RELEASED', 'MANUAL', ?, ?, ?, ?, ?)",
                (project_id, agent_id, owner_id, owner_id, _now(), _now()),
            )
            conn.commit()
        finally:
            conn.close()
        response = self.client.post("/commands/c4/confirm", json={
            "iteration_no": "IT-test-historical", "owner_confirmed": True,
            "owner_confirmation_note": "历史确认", "idempotency_key": "k-historical",
        }, headers=self.headers)
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(response.json()["error"]["code"], "ITERATION_CLOSED")
        conn = self._db()
        try:
            status = conn.execute("SELECT status FROM iterations WHERE iteration_no = 'IT-test-historical'"
                                  ).fetchone()["status"]
            reviews = conn.execute("SELECT COUNT(*) AS n FROM iteration_memory_reviews").fetchone()["n"]
            self.assertEqual(status, "RELEASED")
            self.assertEqual(reviews, 0)
        finally:
            conn.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
