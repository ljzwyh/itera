"""C1 池评估与 C17 条目生命周期（合并命令）契约测试。

运行：python tests/test_c1_c17_lifecycle.py
使用临时数据库，不触碰 storage/ 下的真实数据。

覆盖：
- C1 kind=FEEDBACK / WORKITEM 两个分支、权限、错误码、幂等重放与 scope 隔离、审计 target_type。
- C17 action=CLOSE / REOPEN / MERGE 三个分支、权限、状态约束、错误码、幂等重放与 scope 隔离、审计动作名。
- C17 CLOSE 传反馈编号的结案通道：项目开关、本人确认与原话、角色交集、无角色拒绝、审计 HUMAN/AGENT_PROXY。
- 重排后 C8 反馈清单（progress）与 C9 需求/BUG 清单（type）参数未受影响。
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
WORK = Path(tempfile.mkdtemp(prefix="itera-c1-c17-"))
os.environ["ITERA_DATA_DIR"] = str(WORK)
os.environ["ITERA_DB_PATH"] = str(WORK / "itera.db")
os.environ["ITERA_UPLOAD_DIR"] = str(WORK / "uploads")
os.environ["ITERA_IMAGE_SIGNING_KEY_PATH"] = str(WORK / ".image-signing-key")
sys.path.insert(0, str(ROOT / "backend"))

from fastapi.testclient import TestClient  # noqa: E402

from app.database import connect  # noqa: E402
from app.main import app  # noqa: E402

PROJECT_KEY = "itera-c1-c17"
FULL_ROLES = ["project_admin", "requirement_admin", "reviewer", "executor"]

AGENT_ID = "agt_test_c1c17"
AGENT_SECRET = "test-secret"
AGENT_TOKEN = f"{AGENT_ID}.{AGENT_SECRET}"

READONLY_ID = "agt_test_readonly"
READONLY_TOKEN = f"{READONLY_ID}.test-secret"

LOWPRIV_ID = "agt_test_lowpriv"
LOWPRIV_TOKEN = f"{LOWPRIV_ID}.test-secret"

HUMAN_TOKEN = "sess_test_human"

FEEDBACK_NO = "FB-test-0001"
ITEM_CLOSE = "REQ-test-0101"
ITEM_DONE = "REQ-test-0102"
ITEM_CLOSED = "REQ-test-0103"
ITEM_TARGET = "REQ-test-0104"


def _now() -> str:
    return "2026-12-09T00:00:00+00:00"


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
        conn.execute(
            "INSERT INTO projects(project_key, name, timezone, item_limit, min_fill, created_at) "
            "VALUES(?, ?, 'Asia/Shanghai', 16, 5, ?)",
            (PROJECT_KEY, PROJECT_KEY, now),
        )
        project_id = conn.execute("SELECT id FROM projects WHERE project_key = ?", (PROJECT_KEY,)).fetchone()["id"]
        account_id = conn.execute(
            "INSERT INTO accounts(username, password_hash, display_name, active, created_at) "
            "VALUES('web_tester', 'x', '页面负责人', 1, ?)",
            (now,),
        ).lastrowid
        conn.execute(
            "INSERT INTO sessions(token, account_id, created_at, expires_at) VALUES(?, ?, ?, ?)",
            (HUMAN_TOKEN, account_id, now, "2099-01-01T00:00:00+00:00"),
        )
        owner_id = conn.execute(
            "INSERT INTO members(project_id, kind, name, account_id, roles, active, joined_at, created_at) "
            "VALUES(?, 'human', '测试负责人', ?, ?, 1, ?, ?)",
            (project_id, account_id, json.dumps(FULL_ROLES), now, now),
        ).lastrowid
        for client_id, roles in (
            (AGENT_ID, ["agent_member", *FULL_ROLES]),
            (READONLY_ID, ["agent_member"]),
            (LOWPRIV_ID, ["agent_member", "executor"]),
        ):
            conn.execute(
                "INSERT INTO members(project_id, kind, name, owner_member_id, client_id, secret_hash, roles, "
                "active, joined_at, created_at) VALUES(?, 'agent', ?, ?, ?, ?, ?, 1, ?, ?)",
                (project_id, client_id, owner_id, client_id,
                 hashlib.sha256(AGENT_SECRET.encode()).hexdigest(), json.dumps(roles), now, now),
            )
        conn.execute(
            "INSERT INTO feedbacks(project_id, feedback_no, seq, title, description, status, created_at, updated_at) "
            "VALUES(?, ?, 1, '测试反馈', '反馈描述', 'RECEIVED', ?, ?)",
            (project_id, FEEDBACK_NO, now, now),
        )
        for seq, item_no, status in (
            (1, ITEM_CLOSE, "SCHEDULED"),
            (2, ITEM_DONE, "DONE"),
            (3, ITEM_CLOSED, "CLOSED"),
            (4, ITEM_TARGET, "PENDING"),
        ):
            conn.execute(
                "INSERT INTO work_items(project_id, item_no, seq, type, title, description, status, source, "
                "created_at, updated_at) VALUES(?, ?, ?, 'REQ', ?, '描述', ?, 'MEMBER', ?, ?)",
                (project_id, item_no, seq, f"测试条目 {item_no}", status, now, now),
            )
        conn.commit()
        conn.execute("PRAGMA foreign_keys = ON")
    finally:
        conn.close()


class C1PoolEvaluateTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)
        cls.headers = {"Authorization": f"Bearer {AGENT_TOKEN}"}

    def setUp(self):
        reset_db()

    def _post(self, payload, token=AGENT_TOKEN):
        return self.client.post("/commands/c1", json=payload,
                                headers={"Authorization": f"Bearer {token}"})

    def _audit(self, action):
        conn = connect()
        try:
            return conn.execute(
                "SELECT object_type, object_id FROM audit_logs WHERE action = ? ORDER BY id", (action,)
            ).fetchall()
        finally:
            conn.close()

    def test_feedback_branch_writes_feedback_audit(self):
        response = self._post({
            "kind": "FEEDBACK",
            "items": [{"feedback_no": FEEDBACK_NO, "evaluation": {"priority": "P1"}}],
            "idempotency_key": "c1-fb-1",
        })
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()["data"]
        self.assertEqual(data["command"], "C1")
        self.assertEqual(data["kind"], "FEEDBACK")
        self.assertEqual(data["results"][0]["feedback_no"], FEEDBACK_NO)
        audits = self._audit("evaluation_write")
        self.assertEqual(len(audits), 1)
        self.assertEqual(audits[0]["object_type"], "feedback")
        self.assertEqual(audits[0]["object_id"], FEEDBACK_NO)

    def test_workitem_branch_writes_work_item_audit(self):
        response = self._post({
            "kind": "WORKITEM",
            "items": [{"item_no": ITEM_CLOSE, "evaluation": {"score": 3}}],
            "idempotency_key": "c1-wi-1",
        })
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()["data"]
        self.assertEqual(data["kind"], "WORKITEM")
        self.assertEqual(data["results"][0]["item_no"], ITEM_CLOSE)
        audits = self._audit("evaluation_write")
        self.assertEqual(len(audits), 1)
        self.assertEqual(audits[0]["object_type"], "work_item")

    def test_invalid_kind_rejected(self):
        response = self._post({"kind": "OTHER", "items": [], "idempotency_key": "c1-bad-kind"})
        self.assertEqual(response.status_code, 400, response.text)
        self.assertEqual(response.json()["error"]["code"], "INVALID_KIND")

    def test_missing_items_rejected(self):
        response = self._post({"kind": "FEEDBACK", "items": [], "idempotency_key": "c1-no-items"})
        self.assertEqual(response.status_code, 400, response.text)
        self.assertEqual(response.json()["error"]["code"], "MISSING_ITEMS")

    def test_missing_target_key_matched_to_kind(self):
        feedback = self._post({"kind": "FEEDBACK", "items": [{"item_no": ITEM_CLOSE}],
                               "idempotency_key": "c1-fb-no"})
        self.assertEqual(feedback.status_code, 400, feedback.text)
        self.assertEqual(feedback.json()["error"]["code"], "MISSING_FEEDBACK_NO")
        workitem = self._post({"kind": "WORKITEM", "items": [{"feedback_no": FEEDBACK_NO}],
                               "idempotency_key": "c1-wi-no"})
        self.assertEqual(workitem.status_code, 400, workitem.text)
        self.assertEqual(workitem.json()["error"]["code"], "MISSING_ITEM_NO")

    def test_target_not_found(self):
        response = self._post({"kind": "FEEDBACK", "items": [{"feedback_no": "FB-nope"}],
                               "idempotency_key": "c1-not-found"})
        self.assertEqual(response.status_code, 404, response.text)
        self.assertEqual(response.json()["error"]["code"], "TARGET_NOT_FOUND")

    def test_read_only_agent_forbidden(self):
        response = self._post({"kind": "FEEDBACK", "items": [{"feedback_no": FEEDBACK_NO}],
                               "idempotency_key": "c1-readonly"}, token=READONLY_TOKEN)
        self.assertEqual(response.status_code, 403, response.text)
        self.assertEqual(response.json()["error"]["code"], "FORBIDDEN")

    def test_work_item_done_locked(self):
        response = self._post({"kind": "WORKITEM", "items": [{"item_no": ITEM_DONE}],
                               "idempotency_key": "c1-done"})
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(response.json()["error"]["code"], "WORK_ITEM_LOCKED")

    def test_idempotent_replay_same_kind(self):
        payload = {"kind": "FEEDBACK", "items": [{"feedback_no": FEEDBACK_NO}],
                   "idempotency_key": "c1-idem"}
        first = self._post(payload)
        second = self._post(payload)
        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(second.status_code, 200, second.text)
        self.assertTrue(second.json()["replayed"])
        self.assertEqual(first.json()["data"], second.json()["data"])
        conn = connect()
        try:
            evaluations = conn.execute("SELECT COUNT(*) AS n FROM evaluations").fetchone()["n"]
        finally:
            conn.close()
        self.assertEqual(evaluations, 1)

    def test_same_key_isolated_between_kinds(self):
        feedback = self._post({"kind": "FEEDBACK", "items": [{"feedback_no": FEEDBACK_NO}],
                               "idempotency_key": "shared-key"})
        workitem = self._post({"kind": "WORKITEM", "items": [{"item_no": ITEM_CLOSE}],
                               "idempotency_key": "shared-key"})
        self.assertEqual(feedback.status_code, 200, feedback.text)
        self.assertEqual(workitem.status_code, 200, workitem.text)
        self.assertFalse(workitem.json()["replayed"])
        self.assertEqual(workitem.json()["data"]["kind"], "WORKITEM")
        conn = connect()
        try:
            scopes = {row["scope"] for row in conn.execute("SELECT scope FROM idempotency_keys").fetchall()}
        finally:
            conn.close()
        self.assertEqual(scopes, {"c1_feedback", "c1_workitem"})


class C17LifecycleTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)
        cls.headers = {"Authorization": f"Bearer {AGENT_TOKEN}"}

    def setUp(self):
        reset_db()

    def _post(self, payload, token=AGENT_TOKEN):
        return self.client.post("/commands/c17", json=payload,
                                headers={"Authorization": f"Bearer {token}"})

    def _item(self, item_no):
        conn = connect()
        try:
            return conn.execute("SELECT * FROM work_items WHERE item_no = ?", (item_no,)).fetchone()
        finally:
            conn.close()

    def _audit(self, action):
        conn = connect()
        try:
            return conn.execute("SELECT COUNT(*) AS n FROM audit_logs WHERE action = ?", (action,)).fetchone()["n"]
        finally:
            conn.close()

    def test_close_success_and_audit(self):
        response = self._post({"action": "CLOSE", "item_no": ITEM_CLOSE, "reason": "不再需要",
                               "idempotency_key": "c17-close-1"})
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()["data"]
        self.assertEqual(data["command"], "C17")
        self.assertEqual(data["action"], "CLOSE")
        self.assertEqual(self._item(ITEM_CLOSE)["status"], "CLOSED")
        self.assertEqual(self._audit("work_item_close"), 1)

    def test_close_done_locked(self):
        response = self._post({"action": "CLOSE", "item_no": ITEM_DONE, "idempotency_key": "c17-close-done"})
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(response.json()["error"]["code"], "WORK_ITEM_LOCKED")

    def test_close_already_closed(self):
        response = self._post({"action": "CLOSE", "item_no": ITEM_CLOSED, "idempotency_key": "c17-close-closed"})
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(response.json()["error"]["code"], "WORK_ITEM_CLOSED")

    def test_reopen_success_and_audit(self):
        response = self._post({"action": "REOPEN", "item_no": ITEM_CLOSED, "idempotency_key": "c17-reopen-1"})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self._item(ITEM_CLOSED)["status"], "PENDING")
        self.assertEqual(self._audit("work_item_reopen"), 1)

    def test_reopen_requires_closed(self):
        response = self._post({"action": "REOPEN", "item_no": ITEM_CLOSE, "idempotency_key": "c17-reopen-open"})
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(response.json()["error"]["code"], "WORK_ITEM_NOT_CLOSED")

    def test_merge_success_and_audit(self):
        response = self._post({"action": "MERGE", "item_no": ITEM_CLOSE, "target_no": ITEM_TARGET,
                               "idempotency_key": "c17-merge-1"})
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()["data"]
        self.assertEqual(data["action"], "MERGE")
        self.assertEqual(data["target"]["item_no"], ITEM_TARGET)
        source = self._item(ITEM_CLOSE)
        self.assertEqual(source["status"], "CLOSED")
        self.assertEqual(source["merged_into"], ITEM_TARGET)
        self.assertEqual(self._audit("work_item_mark_duplicate"), 1)

    def test_merge_missing_target(self):
        response = self._post({"action": "MERGE", "item_no": ITEM_CLOSE, "idempotency_key": "c17-merge-notarget"})
        self.assertEqual(response.status_code, 400, response.text)
        self.assertEqual(response.json()["error"]["code"], "MISSING_FIELDS")

    def test_merge_self_invalid(self):
        response = self._post({"action": "MERGE", "item_no": ITEM_CLOSE, "target_no": ITEM_CLOSE,
                               "idempotency_key": "c17-merge-self"})
        self.assertEqual(response.status_code, 400, response.text)
        self.assertEqual(response.json()["error"]["code"], "INVALID_TARGET")

    def test_invalid_action(self):
        response = self._post({"action": "DELETE", "item_no": ITEM_CLOSE, "idempotency_key": "c17-bad"})
        self.assertEqual(response.status_code, 400, response.text)
        self.assertEqual(response.json()["error"]["code"], "INVALID_ACTION")

    def test_low_privilege_forbidden(self):
        response = self._post({"action": "CLOSE", "item_no": ITEM_CLOSE, "idempotency_key": "c17-lowpriv"},
                              token=LOWPRIV_TOKEN)
        self.assertEqual(response.status_code, 403, response.text)
        self.assertEqual(response.json()["error"]["code"], "FORBIDDEN")

    def test_close_idempotent_replay(self):
        payload = {"action": "CLOSE", "item_no": ITEM_CLOSE, "idempotency_key": "c17-close-idem"}
        first = self._post(payload)
        second = self._post(payload)
        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(second.status_code, 200, second.text)
        self.assertTrue(second.json()["replayed"])
        self.assertEqual(first.json()["data"], second.json()["data"])
        self.assertEqual(self._audit("work_item_close"), 1)

    def test_same_key_isolated_between_actions(self):
        close = self._post({"action": "CLOSE", "item_no": ITEM_CLOSE, "idempotency_key": "lifecycle-shared"})
        reopen = self._post({"action": "REOPEN", "item_no": ITEM_CLOSE, "idempotency_key": "lifecycle-shared"})
        self.assertEqual(close.status_code, 200, close.text)
        self.assertEqual(reopen.status_code, 200, reopen.text)
        self.assertFalse(reopen.json()["replayed"])
        conn = connect()
        try:
            scopes = {row["scope"] for row in conn.execute("SELECT scope FROM idempotency_keys").fetchall()}
        finally:
            conn.close()
        self.assertEqual(scopes, {"c17_close", "c17_reopen"})


class FeedbackCloseAgentTest(unittest.TestCase):
    """C17 CLOSE 反馈结案：角色交集 + 项目开关 + 本人确认原话 + 审计来源。"""

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)

    def setUp(self):
        reset_db()

    def _enable(self, allow: bool = True):
        conn = connect()
        try:
            conn.execute("UPDATE projects SET allow_agent_feedback_close = ?", (1 if allow else 0,))
            conn.commit()
        finally:
            conn.close()

    def _close(self, payload, token=AGENT_TOKEN):
        return self.client.post("/commands/c17", json=payload,
                                headers={"Authorization": f"Bearer {token}"})

    def _feedback(self):
        conn = connect()
        try:
            return conn.execute("SELECT * FROM feedbacks WHERE feedback_no = ?",
                                (FEEDBACK_NO,)).fetchone()
        finally:
            conn.close()

    def _close_audit(self):
        conn = connect()
        try:
            row = conn.execute(
                "SELECT before_value, after_value FROM audit_logs WHERE action = 'feedback_close' "
                "ORDER BY id DESC LIMIT 1"
            ).fetchone()
            if not row:
                return None
            return json.loads(row["after_value"])
        finally:
            conn.close()

    def test_close_feedback_success_and_audit(self):
        self._enable()
        response = self._close({
            "action": "CLOSE", "item_no": FEEDBACK_NO, "reason": "非问题",
            "owner_confirmed": True,
            "owner_confirmation_note": "这个不算问题，直接结案",
            "idempotency_key": "c17-fb-close-1",
        })
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()["data"]
        self.assertEqual(data["command"], "C17")
        self.assertEqual(data["action"], "CLOSE")
        self.assertEqual(data["target_type"], "feedback")
        self.assertEqual(data["feedback"]["feedback_no"], FEEDBACK_NO)
        self.assertEqual(self._feedback()["status"], "CLOSED")
        self.assertEqual(self._feedback()["close_reason"], "非问题")
        after = self._close_audit()
        self.assertEqual(after["mode"], "AGENT_PROXY")
        self.assertEqual(after["reason"], "非问题")
        self.assertEqual(after["owner_confirmation_note"], "这个不算问题，直接结案")
        self.assertIn("agent_member_id", after)
        self.assertIn("owner_member_id", after)
        self.assertEqual(after["setting"], "allow_agent_feedback_close")

    def test_close_feedback_switch_disabled(self):
        response = self._close({
            "action": "CLOSE", "item_no": FEEDBACK_NO, "reason": "非问题",
            "owner_confirmed": True, "owner_confirmation_note": "同意结案",
            "idempotency_key": "c17-fb-close-off",
        })
        self.assertEqual(response.status_code, 403, response.text)
        self.assertEqual(response.json()["error"]["code"], "AGENT_FEEDBACK_CLOSE_DISABLED")
        self.assertEqual(self._feedback()["status"], "RECEIVED")

    def test_close_feedback_requires_owner_confirmation(self):
        self._enable()
        response = self._close({
            "action": "CLOSE", "item_no": FEEDBACK_NO, "reason": "非问题",
            "idempotency_key": "c17-fb-close-noconfirm",
        })
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(response.json()["error"]["code"], "FEEDBACK_CLOSE_CONFIRMATION_REQUIRED")

    def test_close_feedback_requires_confirmation_note(self):
        self._enable()
        response = self._close({
            "action": "CLOSE", "item_no": FEEDBACK_NO, "reason": "非问题",
            "owner_confirmed": True, "owner_confirmation_note": "   ",
            "idempotency_key": "c17-fb-close-nonote",
        })
        self.assertEqual(response.status_code, 400, response.text)
        self.assertEqual(response.json()["error"]["code"], "FEEDBACK_CLOSE_CONFIRMATION_REQUIRED")

    def test_close_feedback_requires_reason(self):
        self._enable()
        response = self._close({
            "action": "CLOSE", "item_no": FEEDBACK_NO,
            "owner_confirmed": True, "owner_confirmation_note": "同意结案",
            "idempotency_key": "c17-fb-close-noreason",
        })
        self.assertEqual(response.status_code, 400, response.text)
        self.assertEqual(response.json()["error"]["code"], "MISSING_FIELDS")

    def test_close_feedback_rejects_unknown_reason(self):
        self._enable()
        response = self._close({
            "action": "CLOSE", "item_no": FEEDBACK_NO, "reason": "已处理",
            "owner_confirmed": True, "owner_confirmation_note": "同意结案",
            "idempotency_key": "c17-fb-close-badreason",
        })
        self.assertEqual(response.status_code, 400, response.text)
        self.assertEqual(response.json()["error"]["code"], "INVALID_CLOSE_REASON")

    def test_close_feedback_readonly_agent_forbidden(self):
        self._enable()
        response = self._close({
            "action": "CLOSE", "item_no": FEEDBACK_NO, "reason": "非问题",
            "owner_confirmed": True, "owner_confirmation_note": "同意结案",
            "idempotency_key": "c17-fb-close-readonly",
        }, token=READONLY_TOKEN)
        self.assertEqual(response.status_code, 403, response.text)
        self.assertEqual(response.json()["error"]["code"], "FORBIDDEN")
        self.assertEqual(self._feedback()["status"], "RECEIVED")

    def test_close_feedback_executor_agent_forbidden(self):
        self._enable()
        response = self._close({
            "action": "CLOSE", "item_no": FEEDBACK_NO, "reason": "非问题",
            "owner_confirmed": True, "owner_confirmation_note": "同意结案",
            "idempotency_key": "c17-fb-close-lowpriv",
        }, token=LOWPRIV_TOKEN)
        self.assertEqual(response.status_code, 403, response.text)
        self.assertEqual(response.json()["error"]["code"], "FORBIDDEN")

    def test_feedback_only_supports_close(self):
        response = self._close({"action": "REOPEN", "item_no": FEEDBACK_NO,
                                "idempotency_key": "c17-fb-reopen"})
        self.assertEqual(response.status_code, 400, response.text)
        self.assertEqual(response.json()["error"]["code"], "INVALID_TARGET")

    def test_human_close_audit_mode_human(self):
        response = self.client.post(
            f"/api/feedback/{FEEDBACK_NO}/close", json={"reason": "非问题"},
            headers={"Authorization": f"Bearer {HUMAN_TOKEN}", "X-Project-Key": PROJECT_KEY},
        )
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self._feedback()["status"], "CLOSED")
        self.assertEqual(self._close_audit()["mode"], "HUMAN")

    def test_close_feedback_idempotent_replay(self):
        self._enable()
        payload = {
            "action": "CLOSE", "item_no": FEEDBACK_NO, "reason": "重复",
            "owner_confirmed": True, "owner_confirmation_note": "重复反馈，结案",
            "idempotency_key": "c17-fb-close-idem",
        }
        first = self._close(payload)
        second = self._close(payload)
        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(second.status_code, 200, second.text)
        self.assertTrue(second.json()["replayed"])
        self.assertEqual(first.json()["data"], second.json()["data"])
        conn = connect()
        try:
            count = conn.execute(
                "SELECT COUNT(*) AS n FROM audit_logs WHERE action = 'feedback_close'"
            ).fetchone()["n"]
        finally:
            conn.close()
        self.assertEqual(count, 1)


class ListFilterRegressionTest(unittest.TestCase):
    """重排后 C8 progress（原 C9）与 C9 type（原 C10）筛选不受影响。"""

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)
        cls.headers = {"Authorization": f"Bearer {AGENT_TOKEN}"}

    def setUp(self):
        reset_db()

    def test_feedback_list_keeps_progress_filter(self):
        response = self.client.get("/commands/c8/feedback?progress=NOT_STARTED&page=1&page_size=20",
                                   headers=self.headers)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertIn("progress_options", response.json()["data"])

    def test_workitem_list_keeps_type_filter(self):
        response = self.client.get("/commands/c9/workitems?type=REQ&page=1&page_size=20",
                                   headers=self.headers)
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()["data"]
        self.assertIn("type_counts", data)
        self.assertTrue(data["items"])
        self.assertTrue(all(item["type"] == "REQ" for item in data["items"]))


if __name__ == "__main__":
    unittest.main(verbosity=2)
