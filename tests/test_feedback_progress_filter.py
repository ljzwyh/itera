"""反馈列表「交付进度」筛选与详情徽标契约测试。

覆盖：
1. 未开始 / 进行中 / 已完成 / 已发布 / 已中止五种口径，均复用 feedback_downstream；
2. 多条目汇总的固定优先级（任一条目进行中即进行中、全部完成且已发布即已发布等）；
3. 与状态 tab、关键字搜索叠加；
4. C8 命令同样支持交付进度筛选；
5. 只读角色裁剪内部字段但不影响进度信息；
6. 前端筛选渲染与详情组合徽标源码契约。

运行：python -m pytest tests/test_feedback_progress_filter.py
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
WORK = Path(tempfile.mkdtemp(prefix="itera-progress-filter-"))
os.environ["ITERA_DATA_DIR"] = str(WORK)
os.environ["ITERA_DB_PATH"] = str(WORK / "itera.db")
os.environ["ITERA_UPLOAD_DIR"] = str(WORK / "uploads")
os.environ["ITERA_IMAGE_SIGNING_KEY_PATH"] = str(WORK / ".image-signing-key")
sys.path.insert(0, str(ROOT / "backend"))

from fastapi.testclient import TestClient  # noqa: E402

from app.database import connect  # noqa: E402
from app.main import app  # noqa: E402

CLIENT_ID = "agt_progress_test"
SECRET = "progress-secret"
TOKEN = f"{CLIENT_ID}.{SECRET}"
RO_CLIENT_ID = "agt_progress_readonly"
RO_SECRET = "progress-readonly-secret"


def _now() -> str:
    return "2026-12-08T00:00:00+00:00"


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
            "VALUES('itera-progress', 'itera-progress', 'Asia/Shanghai', 16, 5, ?)", (now,),
        )
        project_id = conn.execute(
            "SELECT id FROM projects WHERE project_key = 'itera-progress'").fetchone()["id"]
        owner_id = conn.execute(
            "INSERT INTO members(project_id, kind, name, roles, active, joined_at, created_at) "
            "VALUES(?, 'human', '测试负责人', ?, 1, ?, ?)",
            (project_id, json.dumps(
                ["project_admin", "requirement_admin", "reviewer", "executor"]), now, now),
        ).lastrowid
        conn.execute(
            "INSERT INTO members(project_id, kind, name, owner_member_id, client_id, secret_hash, "
            "roles, active, joined_at, created_at) VALUES(?, 'agent', '进度测试 Agent', ?, ?, ?, ?, 1, ?, ?)",
            (project_id, owner_id, CLIENT_ID, hashlib.sha256(SECRET.encode()).hexdigest(),
             json.dumps(["agent_member", "executor", "reviewer"]), now, now),
        )
        conn.execute(
            "INSERT INTO members(project_id, kind, name, owner_member_id, client_id, secret_hash, "
            "roles, active, joined_at, created_at) VALUES(?, 'agent', '只读 Agent', ?, ?, ?, ?, 1, ?, ?)",
            (project_id, owner_id, RO_CLIENT_ID, hashlib.sha256(RO_SECRET.encode()).hexdigest(),
             json.dumps(["agent_member"]), now, now),
        )
        conn.commit()
    finally:
        conn.close()


class FeedbackProgressFilterTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.client = TestClient(app)
        cls.headers = {"Authorization": f"Bearer {TOKEN}"}
        cls.ro_headers = {"Authorization": f"Bearer {RO_CLIENT_ID}.{RO_SECRET}"}

    def setUp(self):
        reset_db()
        self._seq = 0

    def _db(self):
        return connect()

    def _project(self, conn):
        project_id = conn.execute(
            "SELECT id FROM projects WHERE project_key='itera-progress'").fetchone()["id"]
        owner_id = conn.execute("SELECT id FROM members WHERE kind='human'").fetchone()["id"]
        return project_id, owner_id

    def _feedback(self, no: str, title: str, status: str = "TRIAGING",
                  promoted_to: str | None = None, contact: str = "客户联系方式") -> None:
        self._seq += 1
        conn = self._db()
        try:
            project_id, owner_id = self._project(conn)
            now = _now()
            conn.execute(
                "INSERT INTO feedbacks(project_id, feedback_no, seq, title, description, contact, "
                "environment, source, creator_member_id, status, promoted_to, promoted_by, promoted_at, "
                "created_at, updated_at) VALUES(?, ?, ?, ?, '反馈描述', ?, '浏览器 A', 'PUBLIC', ?, ?, ?, ?, ?, ?, ?)",
                (project_id, no, self._seq, title, contact, owner_id, status, promoted_to,
                 owner_id, now, now, now),
            )
            conn.commit()
        finally:
            conn.close()

    def _iteration(self, no: str, status: str, version: str | None = None) -> int:
        self._seq += 1
        conn = self._db()
        try:
            project_id, owner_id = self._project(conn)
            agent_id = conn.execute(
                "SELECT id FROM members WHERE client_id=?", (CLIENT_ID,)).fetchone()["id"]
            released_at = _now() if status == "RELEASED" else None
            cursor = conn.execute(
                "INSERT INTO iterations(project_id, iteration_no, seq, status, creation_path, "
                "executor_member_id, executor_owner_member_id, responsible_member_id, "
                "completion_confirmed_at, released_at, released_by, release_mode, release_version, "
                "created_at, updated_at) VALUES(?, ?, ?, ?, 'MANUAL', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (project_id, no, self._seq, status, agent_id, owner_id, owner_id,
                 released_at, released_at, owner_id if status == "RELEASED" else None,
                 "HUMAN" if status == "RELEASED" else None, version, _now(), _now()),
            )
            iteration_id = cursor.lastrowid
            conn.commit()
            return iteration_id
        finally:
            conn.close()

    def _item(self, item_no: str, feedback_no: str, status: str,
              iteration_id: int | None = None, merged_into: str | None = None) -> None:
        self._seq += 1
        conn = self._db()
        try:
            project_id, owner_id = self._project(conn)
            conn.execute(
                "INSERT INTO work_items(project_id, item_no, seq, type, title, description, domain, "
                "status, source, source_feedback, merged_into, iteration_id, creator_member_id, "
                "owner_member_id, created_at, updated_at) VALUES(?, ?, ?, 'REQ', ?, '条目描述', '测试域', "
                "?, 'MEMBER', ?, ?, ?, ?, ?, ?, ?)",
                (project_id, item_no, self._seq, f"条目 {item_no}", status, feedback_no,
                 merged_into, iteration_id, owner_id, owner_id, _now(), _now()),
            )
            if iteration_id:
                conn.execute(
                    "INSERT INTO iteration_items(iteration_id, item_no, position, added_at) VALUES(?, ?, ?, ?)",
                    (iteration_id, item_no, self._seq, _now()),
                )
            conn.commit()
        finally:
            conn.close()

    def _list(self, query: str = "", headers=None):
        response = self.client.get(
            f"/api/projects/itera-progress/feedback?page=1&page_size=50{query}",
            headers=headers or self.headers,
        )
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["data"]

    def _numbers(self, data) -> set[str]:
        return {row["feedback_no"] for row in data["items"]}

    def _seed_five_statuses(self) -> None:
        self._feedback("FB-none", "未开始反馈")
        self._feedback("FB-progress", "进行中反馈")
        progress_it = self._iteration("IT-progress", "IN_EXECUTION")
        self._item("WI-progress", "FB-progress", "SCHEDULED", iteration_id=progress_it)

        self._feedback("FB-done", "已完成反馈")
        self._item("WI-done", "FB-done", "DONE")

        self._feedback("FB-released", "已发布反馈")
        released_it = self._iteration("IT-released", "RELEASED", version="1.14.1")
        self._item("WI-released", "FB-released", "DONE", iteration_id=released_it)

        self._feedback("FB-aborted", "已中止反馈")
        aborted_it = self._iteration("IT-aborted", "ABORTED")
        self._item("WI-aborted", "FB-aborted", "PENDING", iteration_id=aborted_it)
        conn = self._db()
        try:
            conn.execute("UPDATE work_items SET iteration_id=NULL WHERE item_no='WI-aborted'")
            conn.commit()
        finally:
            conn.close()

    def test_progress_options_and_invalid_value(self) -> None:
        data = self._list()
        self.assertEqual([item["value"] for item in data["progress_options"]],
                         ["NOT_STARTED", "IN_PROGRESS", "COMPLETED", "RELEASED", "ABORTED"])
        response = self.client.get(
            "/api/projects/itera-progress/feedback?progress=NOT_A_STATUS", headers=self.headers)
        self.assertEqual(response.status_code, 400, response.text)
        self.assertEqual(response.json()["error"]["code"], "INVALID_DELIVERY_PROGRESS")

    def test_each_delivery_status_filter(self) -> None:
        self._seed_five_statuses()
        expected = {
            "NOT_STARTED": {"FB-none"},
            "IN_PROGRESS": {"FB-progress"},
            "COMPLETED": {"FB-done"},
            "RELEASED": {"FB-released"},
            "ABORTED": {"FB-aborted"},
        }
        for status, numbers in expected.items():
            with self.subTest(status=status):
                data = self._list(f"&progress={status}")
                self.assertEqual(self._numbers(data), numbers)
                self.assertEqual(data["progress"], status)
        # 中文展示名与空值「全部」也接受
        self.assertEqual(self._numbers(self._list("&progress=已发布")), {"FB-released"})
        self.assertEqual(len(self._numbers(self._list("&progress=全部"))), 5)

    def test_multi_item_aggregate_priority(self) -> None:
        self._feedback("FB-mixed-active", "进行中优先")
        progress_it = self._iteration("IT-mixed-active", "IN_EXECUTION")
        self._item("WI-mixed-a", "FB-mixed-active", "SCHEDULED", iteration_id=progress_it)
        released_it = self._iteration("IT-mixed-released", "RELEASED", version="1.14.1")
        self._item("WI-mixed-b", "FB-mixed-active", "DONE", iteration_id=released_it)

        self._feedback("FB-mixed-done", "部分完成")
        self._item("WI-mixed-c", "FB-mixed-done", "DONE")
        self._item("WI-mixed-d", "FB-mixed-done", "CLOSED")

        self._feedback("FB-all-released", "全部发布")
        second_it = self._iteration("IT-all-released-2", "RELEASED", version="1.14.2")
        self._item("WI-all-released-a", "FB-all-released", "DONE", iteration_id=released_it)
        self._item("WI-all-released-b", "FB-all-released", "DONE", iteration_id=second_it)

        active = self._list("&progress=IN_PROGRESS")
        self.assertIn("FB-mixed-active", self._numbers(active))
        row = next(item for item in active["items"] if item["feedback_no"] == "FB-mixed-active")
        self.assertEqual(row["downstream"]["compact_summary"], "进行中 · 已发布 1/2 条")

        done = self._list("&progress=COMPLETED")
        self.assertIn("FB-mixed-done", self._numbers(done))
        row = next(item for item in done["items"] if item["feedback_no"] == "FB-mixed-done")
        self.assertEqual(row["downstream"]["compact_summary"], "已完成 2 条 · 未发布")

        released = self._list("&progress=RELEASED")
        self.assertIn("FB-all-released", self._numbers(released))
        row = next(item for item in released["items"] if item["feedback_no"] == "FB-all-released")
        self.assertEqual(row["downstream"]["compact_summary"], "已发布 1.14.1 等 2 个版本")

    def test_stack_status_keyword_and_progress(self) -> None:
        self._feedback("FB-stack", "导出筛选叠加测试", status="PROMOTED", promoted_to="WI-stack")
        progress_it = self._iteration("IT-stack", "IN_EXECUTION")
        self._item("WI-stack", "FB-stack", "SCHEDULED", iteration_id=progress_it)
        self._feedback("FB-other", "导出但已发布", status="PROMOTED", promoted_to="WI-other")
        released_it = self._iteration("IT-other", "RELEASED", version="1.14.1")
        self._item("WI-other", "FB-other", "DONE", iteration_id=released_it)

        data = self._list("&status=PROMOTED&q=导出筛选&progress=IN_PROGRESS")
        self.assertEqual(self._numbers(data), {"FB-stack"})

        response = self.client.get(
            "/commands/c8/feedback?status=PROMOTED&q=导出筛选&progress=IN_PROGRESS&page=1&page_size=20",
            headers=self.headers,
        )
        self.assertEqual(response.status_code, 200, response.text)
        c9 = response.json()["data"]
        self.assertEqual(c9["filters"]["progress"], "IN_PROGRESS")
        self.assertEqual({item["feedback_no"] for item in c9["items"]}, {"FB-stack"})
        self.assertEqual(c9["items"][0]["delivery_status"], "IN_PROGRESS")
        self.assertIn("进行中", c9["items"][0]["one_line"])

    def test_readonly_filter_keeps_progress_but_hides_internal(self) -> None:
        self._feedback("FB-ro", "只读进度", status="PROMOTED", promoted_to="WI-ro")
        released_it = self._iteration("IT-ro", "RELEASED", version="1.14.1")
        self._item("WI-ro", "FB-ro", "DONE", iteration_id=released_it)
        data = self._list("&progress=RELEASED", headers=self.ro_headers)
        self.assertFalse(data["can_view_internal"])
        row = next(item for item in data["items"] if item["feedback_no"] == "FB-ro")
        self.assertEqual(row["downstream"]["delivery_status"], "RELEASED")
        self.assertEqual(row["downstream"]["compact_summary"], "已发布 1.14.1")
        for key in ("contact", "evaluations", "promoted_by", "submitter", "close_reason"):
            self.assertNotIn(key, row)


class FeedbackProgressFrontendContractTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.source = (ROOT / "frontend" / "assets" / "app.js").read_text(encoding="utf-8")

    def test_progress_filter_rendered_and_bound(self) -> None:
        self.assertIn("const DELIVERY_PROGRESS_OPTIONS", self.source)
        for label in ("未开始", "进行中", "已完成", "已发布", "已中止"):
            self.assertIn(label, self.source)
        self.assertIn("id=\"fb-progress\"", self.source)
        self.assertIn("params.set('progress'", self.source)
        self.assertIn("data-progress", self.source)

    def test_detail_combined_badge_and_promoted_label(self) -> None:
        self.assertIn("function feedbackCombinedBadge", self.source)
        self.assertIn("feedbackCombinedBadge(fb)", self.source)
        self.assertIn("转正条目：${fb.promoted_to}", self.source)
        self.assertNotIn("已转正：${fb.promoted_to}", self.source)


if __name__ == "__main__":
    unittest.main(verbosity=2)
