"""C3 完成报告与记忆评估契约测试。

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
            "iteration_release_note_versions", "iteration_memory_reviews", "iteration_items",
            "iterations", "project_memories", "idempotency_keys", "audit_logs", "notifications",
            "images", "evaluations", "feedbacks", "work_items", "members", "projects",
            "strategy_versions", "project_overviews", "sessions", "accounts",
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
        "release_note": {"add": ["新增：契约测试条目"], "fix": [], "adjust": []},
        "memory_review": {"decision": "SKIPPED", "memory_nos": [], "reason": "本轮无需更新"},
        "idempotency_key": "k-default",
    }
    body.update(overrides)
    return body


class C3MemoryReviewTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)
        cls.headers = {"Authorization": f"Bearer {TOKEN}"}

    def setUp(self):
        reset_db()

    def _submit(self, **overrides):
        return self.client.post("/commands/c3/submit-report", json=submit_payload(**overrides),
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

    def test_empty_release_note_rejected_and_not_persisted(self):
        response = self._submit(release_note={"add": [], "fix": [], "adjust": []})
        self.assertEqual(response.status_code, 400, response.text)
        self.assertEqual(response.json()["error"]["code"], "RELEASE_NOTE_REQUIRED")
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
        blocked = self.client.post("/commands/c3/confirm", json=confirm_body, headers=self.headers)
        self.assertEqual(blocked.status_code, 409, blocked.text)
        self.assertEqual(blocked.json()["error"]["code"], "MEMORY_REVIEW_REQUIRED")

        backfill = self.client.post("/commands/c6", json={
            "action": "EVALUATE", "iteration_no": ITERATION_NO,
            "decision": "SKIPPED", "reason": "历史数据补录",
            "idempotency_key": "k-backfill",
        }, headers=self.headers)
        self.assertEqual(backfill.status_code, 200, backfill.text)

        confirm_body["idempotency_key"] = "k-confirm-2"
        confirmed = self.client.post("/commands/c3/confirm", json=confirm_body, headers=self.headers)
        self.assertEqual(confirmed.status_code, 200, confirmed.text)
        self.assertEqual(confirmed.json()["data"]["memory_review"]["status"], "SKIPPED")

    def test_confirm_rejects_legacy_empty_release_note(self):
        submitted = self._submit(idempotency_key="k-confirm-note-seed",
                                 memory_review={"decision": "SKIPPED", "memory_nos": [],
                                                "reason": "本轮无需更新"})
        self.assertEqual(submitted.status_code, 200, submitted.text)
        conn = self._db()
        try:
            stored = json.loads(conn.execute(
                "SELECT completion_report FROM iterations WHERE iteration_no = ?", (ITERATION_NO,)
            ).fetchone()["completion_report"])
            stored["release_note_draft"] = {"add": [], "fix": [], "adjust": [], "text": ""}
            conn.execute(
                "UPDATE iterations SET completion_report = ?, release_note = ? WHERE iteration_no = ?",
                (json.dumps(stored), json.dumps({"add": [], "fix": [], "adjust": [], "text": ""}), ITERATION_NO),
            )
            conn.commit()
        finally:
            conn.close()
        response = self.client.post("/commands/c3/confirm", json={
            "iteration_no": ITERATION_NO, "owner_confirmed": True,
            "owner_confirmation_note": "确认研发完成", "idempotency_key": "k-confirm-empty-note",
        }, headers=self.headers)
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(response.json()["error"]["code"], "RELEASE_NOTE_REQUIRED")
        conn = self._db()
        try:
            status = conn.execute("SELECT status FROM iterations WHERE iteration_no = ?",
                                  (ITERATION_NO,)).fetchone()["status"]
            self.assertEqual(status, "IN_EXECUTION")
        finally:
            conn.close()

    def test_release_rejects_empty_release_note(self):
        conn = self._db()
        try:
            project_id = conn.execute("SELECT id FROM projects WHERE project_key = 'itera-test'").fetchone()["id"]
            owner_id = conn.execute("SELECT id FROM members WHERE kind = 'human'").fetchone()["id"]
            agent_id = conn.execute("SELECT id FROM members WHERE kind = 'agent'").fetchone()["id"]
            conn.execute("UPDATE members SET roles = ? WHERE id = ?", (json.dumps(["project_admin"]), owner_id))
            conn.execute("UPDATE members SET roles = ? WHERE id = ?",
                         (json.dumps(["agent_member", "project_admin"]), agent_id))
            conn.execute(
                "UPDATE iterations SET status = 'DEV_DONE', completion_report = ?, release_note = ? "
                "WHERE iteration_no = ?",
                (json.dumps({"markdown": REPORT}),
                 json.dumps({"add": [], "fix": [], "adjust": [], "text": ""}), ITERATION_NO),
            )
            conn.execute(
                "INSERT INTO iteration_report_revisions(iteration_id, revision_no, markdown, editor_member_id, "
                "diff_note, created_at) SELECT id, 1, ?, ?, '', ? FROM iterations WHERE iteration_no = ?",
                (REPORT, agent_id, _now(), ITERATION_NO),
            )
            conn.commit()
        finally:
            conn.close()
        response = self.client.post("/commands/c3/release", json={
            "iteration_no": ITERATION_NO, "release_version": "1.0.0",
            "owner_confirmed": True, "owner_confirmation_note": "可以发布",
            "idempotency_key": "k-release-empty-note",
        }, headers=self.headers)
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(response.json()["error"]["code"], "RELEASE_NOTE_REQUIRED")
        conn = self._db()
        try:
            row = conn.execute("SELECT status, release_version FROM iterations WHERE iteration_no = ?",
                               (ITERATION_NO,)).fetchone()
            self.assertEqual(row["status"], "DEV_DONE")
            self.assertIsNone(row["release_version"])
        finally:
            conn.close()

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
        response = self.client.post("/commands/c3/confirm", json={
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

    # ---- 迭代 0015 新增验收：0093 排序 / 0087 发布字段回读 / 0090 记忆排除 / 0088 成员筛选 ----

    def _seed_released(self, iteration_no: str, **fields) -> None:
        conn = self._db()
        try:
            project_id = conn.execute("SELECT id FROM projects WHERE project_key='itera-test'").fetchone()["id"]
            owner_id = conn.execute("SELECT id FROM members WHERE kind='human'").fetchone()["id"]
            agent_id = conn.execute("SELECT id FROM members WHERE kind='agent'").fetchone()["id"]
            released_at = fields.pop("released_at", "2026-12-06T00:00:00+00:00")
            conn.execute(
                "INSERT INTO iterations(project_id, iteration_no, seq, status, creation_path, "
                "executor_member_id, executor_owner_member_id, responsible_member_id, released_at, "
                "released_by, release_mode, release_version, release_note, release_note_adopted, "
                "created_at, updated_at) VALUES(?, ?, ?, 'RELEASED', 'MANUAL', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (project_id, iteration_no, fields.pop("seq", 2), agent_id, owner_id, owner_id, released_at,
                 fields.pop("released_by", owner_id), fields.pop("release_mode", "AGENT_PROXY"),
                 fields.pop("release_version", "1.10.0"), fields.pop("release_note", "{}"),
                 fields.pop("release_note_adopted", 1), released_at, released_at),
            )
            conn.commit()
        finally:
            conn.close()

    def test_iteration_list_active_before_released(self):
        # 已发布迭代的发布时间晚于活跃迭代的创建时间，活跃态仍必须排在前面（0093）。
        self._seed_released("IT-test-released", released_at="2026-12-06T00:00:00+00:00")
        resp = self.client.get("/api/projects/itera-test/iterations?status=ALL", headers=self.headers)
        self.assertEqual(resp.status_code, 200, resp.text)
        nos = [row["iteration_no"] for row in resp.json()["data"]["items"]]
        self.assertLess(nos.index(ITERATION_NO), nos.index("IT-test-released"))

    def test_c4_list_by_iteration_no_returns_release_fields(self):
        note = {"add": ["新增：A"], "fix": ["修复：B"], "adjust": ["调整：C"], "text": "发布说明"}
        self._seed_released("IT-test-pub", release_note=json.dumps(note))
        resp = self.client.get("/commands/c3/iterations?iteration_no=IT-test-pub", headers=self.headers)
        self.assertEqual(resp.status_code, 200, resp.text)
        items = resp.json()["data"]["items"]
        self.assertEqual(len(items), 1)
        item = items[0]
        self.assertEqual(item["release_version"], "1.10.0")
        self.assertEqual(item["release_note"]["content"]["add"], ["新增：A"])
        self.assertEqual(item["release_note"]["content"]["fix"], ["修复：B"])
        self.assertEqual(item["release_note"]["content"]["adjust"], ["调整：C"])
        self.assertTrue(item["release_note"]["adopted"])
        self.assertIsNotNone(item["released_by"])
        self.assertIsNotNone(item["released_at"])
        self.assertEqual(item["release_mode"], "AGENT_PROXY")

        # status=RELEASED 也能回读到同一条发布迭代。
        ls = self.client.get("/commands/c3/iterations?status=RELEASED", headers=self.headers)
        self.assertEqual(ls.status_code, 200, ls.text)
        self.assertIn("IT-test-pub", [row["iteration_no"] for row in ls.json()["data"]["items"]])

        # 非发布态字段结构保持一致，无值用 null 表达。
        draft = self.client.get(f"/commands/c3/iterations?iteration_no={ITERATION_NO}", headers=self.headers)
        self.assertEqual(draft.status_code, 200, draft.text)
        row = draft.json()["data"]["items"][0]
        self.assertIsNone(row["release_version"])
        self.assertIsNone(row["release_note"])
        self.assertIsNone(row["released_by"])
        self.assertIsNone(row["release_mode"])
        self.assertIn("release_note", row)

    def test_memories_exclude_project_intro_from_list_and_counts(self):
        conn = self._db()
        try:
            project_id = conn.execute("SELECT id FROM projects WHERE project_key='itera-test'").fetchone()["id"]
            owner_id = conn.execute("SELECT id FROM members WHERE kind='human'").fetchone()["id"]
            for seq, no in ((2, "MEM-test-intro-1"), (3, "MEM-test-intro-2")):
                conn.execute(
                    "INSERT INTO project_memories(project_id, memory_no, seq, kind, content, tags, "
                    "author_member_id, author_owner_member_id, status, created_at, updated_at) "
                    "VALUES(?, ?, ?, 'context', '项目介绍正文', ?, ?, ?, 'active', ?, ?)",
                    (project_id, no, seq, json.dumps(["项目介绍"], ensure_ascii=False), owner_id, owner_id, _now(), _now()),
                )
            conn.commit()
        finally:
            conn.close()
        resp = self.client.get("/api/projects/itera-test/memories?page=1&page_size=20", headers=self.headers)
        self.assertEqual(resp.status_code, 200, resp.text)
        data = resp.json()["data"]
        self.assertEqual(data["total"], 1)
        self.assertNotIn("MEM-test-intro-1", [row["memory_no"] for row in data["items"]])
        self.assertEqual(data["counts"]["active"], 1)

        overview = self.client.get("/api/projects/itera-test/progress-overview", headers=self.headers)
        self.assertEqual(overview.status_code, 200, overview.text)
        counts = overview.json()["data"]["memory_counts"]
        self.assertEqual(counts["active"], 1)

    def test_members_kind_filter(self):
        humans = self.client.get(
            "/api/projects/itera-test/members?kind=human&page=1&page_size=20", headers=self.headers)
        agents = self.client.get(
            "/api/projects/itera-test/members?kind=agent&page=1&page_size=20", headers=self.headers)
        self.assertEqual(humans.status_code, 200, humans.text)
        self.assertEqual(agents.status_code, 200, agents.text)
        self.assertTrue(all(row["kind"] == "human" for row in humans.json()["data"]["items"]))
        self.assertTrue(all(row["kind"] == "agent" for row in agents.json()["data"]["items"]))


class C15GoalLockTest(unittest.TestCase):
    """C15 目标锁定口径：完成报告草稿（未确认研发完成）仍可改；确认研发完成、已发布或已中止后锁定。"""

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)
        cls.headers = {"Authorization": f"Bearer {TOKEN}"}

    def setUp(self):
        reset_db()
        self._grant_goal_admin()

    def _db(self):
        return connect()

    def _grant_goal_admin(self):
        conn = self._db()
        try:
            owner_id = conn.execute("SELECT id FROM members WHERE kind='human'").fetchone()["id"]
            agent_id = conn.execute("SELECT id FROM members WHERE kind='agent'").fetchone()["id"]
            conn.execute("UPDATE members SET roles = ? WHERE id = ?",
                         (json.dumps(["executor", "requirement_admin", "project_admin"]), owner_id))
            conn.execute("UPDATE members SET roles = ? WHERE id = ?",
                         (json.dumps(["agent_member", "executor", "requirement_admin", "project_admin"]), agent_id))
            conn.commit()
        finally:
            conn.close()

    def _set_status(self, status):
        conn = self._db()
        try:
            conn.execute("UPDATE iterations SET status = ? WHERE iteration_no = ?", (status, ITERATION_NO))
            conn.commit()
        finally:
            conn.close()

    def _c16(self, goal, key):
        return self.client.post("/commands/c15/goal", json={
            "iteration_no": ITERATION_NO, "goal_period": goal, "idempotency_key": key,
        }, headers=self.headers)

    def _detail_actions(self):
        resp = self.client.get(f"/api/iterations/{ITERATION_NO}", headers=self.headers)
        self.assertEqual(resp.status_code, 200, resp.text)
        return resp.json()["data"]["available_actions"]

    def test_draft_report_allows_goal_update(self):
        submitted = self.client.post("/commands/c3/submit-report", json=submit_payload(),
                                     headers=self.headers)
        self.assertEqual(submitted.status_code, 200, submitted.text)
        conn = self._db()
        try:
            row = conn.execute("SELECT status, completion_report FROM iterations WHERE iteration_no=?",
                               (ITERATION_NO,)).fetchone()
            self.assertEqual(row["status"], "IN_EXECUTION")
            self.assertIsNotNone(row["completion_report"])
        finally:
            conn.close()
        # 前端按钮可见性：草稿报告未确认时仍下发 EDIT_GOAL。
        self.assertIn("EDIT_GOAL", self._detail_actions())

        resp = self._c16("新目标：四个顶部子 tab", "goal-draft")
        self.assertEqual(resp.status_code, 200, resp.text)
        data = resp.json()["data"]
        self.assertTrue(data["changed"])
        self.assertEqual(data["version_no"], 2)  # 初始版本 + 本次修改
        self.assertEqual(data["goal_period"], "新目标：四个顶部子 tab")

    def test_confirmed_dev_done_locks_goal(self):
        self._set_status("DEV_DONE")
        self.assertNotIn("EDIT_GOAL", self._detail_actions())
        resp = self._c16("确认后不应可改", "goal-devdone")
        self.assertEqual(resp.status_code, 409, resp.text)
        self.assertEqual(resp.json()["error"]["code"], "ITERATION_GOAL_LOCKED")
        self.assertNotIn("撤回", resp.json()["error"]["message"])

    def test_released_locks_goal(self):
        self._set_status("RELEASED")
        self.assertNotIn("EDIT_GOAL", self._detail_actions())
        resp = self._c16("发布后不应可改", "goal-released")
        self.assertEqual(resp.status_code, 409, resp.text)
        self.assertEqual(resp.json()["error"]["code"], "ITERATION_GOAL_LOCKED")


class ReleaseNoteLifecycleTest(unittest.TestCase):
    """更新说明生命周期：发布入参优先、最终内容校验、已发布订正与审计。"""

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)
        cls.headers = {"Authorization": f"Bearer {TOKEN}"}

    def setUp(self):
        reset_db()
        self._grant_admin()

    def _db(self):
        return connect()

    def _grant_admin(self):
        conn = self._db()
        try:
            owner_id = conn.execute("SELECT id FROM members WHERE kind='human'").fetchone()["id"]
            agent_id = conn.execute("SELECT id FROM members WHERE kind='agent'").fetchone()["id"]
            conn.execute("UPDATE members SET roles = ? WHERE id = ?",
                         (json.dumps(["executor", "requirement_admin", "project_admin"]), owner_id))
            conn.execute("UPDATE members SET roles = ? WHERE id = ?",
                         (json.dumps(["agent_member", "executor", "requirement_admin", "project_admin"]), agent_id))
            conn.commit()
        finally:
            conn.close()

    def _seed_dev_done(self, stored_note):
        conn = self._db()
        try:
            conn.execute(
                "UPDATE iterations SET status='DEV_DONE', completion_report=?, release_note=? "
                "WHERE iteration_no=?",
                (json.dumps({"markdown": REPORT, "draft": False, "release_note_draft": stored_note}),
                 json.dumps(stored_note), ITERATION_NO),
            )
            conn.commit()
        finally:
            conn.close()

    def _seed_released(self, note):
        conn = self._db()
        try:
            now = _now()
            conn.execute(
                "UPDATE iterations SET status='RELEASED', released_at=?, released_by=?, "
                "release_mode='HUMAN', release_version='1.0.0', release_note=?, "
                "release_note_adopted=1, completion_report=? WHERE iteration_no=?",
                (now, conn.execute("SELECT id FROM members WHERE kind='human'").fetchone()["id"],
                 json.dumps(note),
                 json.dumps({"markdown": REPORT, "draft": False, "release_note_draft": note}),
                 ITERATION_NO),
            )
            conn.commit()
        finally:
            conn.close()

    def _release(self, key, payload):
        body = {
            "iteration_no": ITERATION_NO, "release_version": "1.13.0",
            "owner_confirmed": True, "owner_confirmation_note": "可以发布",
            "idempotency_key": key,
        }
        body.update(payload)
        return self.client.post("/commands/c3/release", json=body, headers=self.headers)

    def _correct(self, key, payload):
        body = {"iteration_no": ITERATION_NO, "idempotency_key": key}
        body.update(payload)
        return self.client.post("/commands/c3/update-release-note", json=body, headers=self.headers)

    def test_release_note_input_overrides_stored(self):
        self._seed_dev_done({"add": ["旧说明"], "fix": [], "adjust": [], "text": "旧说明"})
        response = self._release("rel-override", {
            "release_note": {"add": ["新说明 A"], "fix": ["修复 B"], "adjust": []},
        })
        self.assertEqual(response.status_code, 200, response.text)
        note = response.json()["data"]["iteration"]["release_note"]
        self.assertEqual(note["content"]["add"], ["新说明 A"])
        self.assertEqual(note["content"]["fix"], ["修复 B"])
        self.assertTrue(note["adopted"])
        self.assertEqual(note["version_no"], 1)
        self.assertEqual(note["history"][0]["source"], "RELEASE")

        conn = self._db()
        try:
            row = conn.execute("SELECT release_note, release_note_adopted FROM iterations "
                               "WHERE iteration_no=?", (ITERATION_NO,)).fetchone()
            self.assertEqual(json.loads(row["release_note"])["add"], ["新说明 A"])
            self.assertEqual(row["release_note_adopted"], 1)
            audit_row = conn.execute(
                "SELECT after_value FROM audit_logs WHERE action='iteration_release'"
            ).fetchone()
            self.assertEqual(json.loads(audit_row["after_value"])["release_note_version_no"], 1)
        finally:
            conn.close()

    def test_release_without_note_reuses_stored(self):
        self._seed_dev_done({"add": ["沿用说明"], "fix": [], "adjust": [], "text": "沿用说明"})
        response = self._release("rel-reuse", {})
        self.assertEqual(response.status_code, 200, response.text)
        note = response.json()["data"]["iteration"]["release_note"]
        self.assertEqual(note["content"]["add"], ["沿用说明"])
        self.assertEqual(note["version_no"], 1)
        self.assertEqual(note["history"][0]["source"], "RELEASE")

    def test_release_rejects_only_version_without_note(self):
        self._seed_dev_done({"add": [], "fix": [], "adjust": [], "text": ""})
        response = self._release("rel-empty", {})
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(response.json()["error"]["code"], "RELEASE_NOTE_REQUIRED")

    def test_release_rejects_empty_provided_note(self):
        self._seed_dev_done({"add": ["库中说明"], "fix": [], "adjust": [], "text": "库中说明"})
        response = self._release("rel-empty-input", {"release_note": {"add": [], "fix": [], "adjust": []}})
        self.assertEqual(response.status_code, 400, response.text)
        self.assertEqual(response.json()["error"]["code"], "RELEASE_NOTE_REQUIRED")

    def test_agent_correction_updates_note_history_audit_and_overview(self):
        self._seed_released({"add": ["旧说明"], "fix": [], "adjust": [], "text": "旧说明"})
        response = self._correct("corr-ok", {
            "release_note": {"add": ["订正后新增"], "fix": ["订正后修复"], "adjust": []},
            "reason": "与实际交付不符",
            "expected_version_no": 0,
        })
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()["data"]
        note = data["release_note"]
        self.assertEqual(note["content"]["add"], ["订正后新增"])
        self.assertEqual(note["version_no"], 1)
        self.assertEqual(note["history"][0]["source"], "CORRECTION")
        self.assertEqual(note["history"][0]["reason"], "与实际交付不符")
        self.assertTrue(note["history"][0]["is_agent_proxy"])

        conn = self._db()
        try:
            owner_id = conn.execute("SELECT id FROM members WHERE kind='human'").fetchone()["id"]
            agent_id = conn.execute("SELECT id FROM members WHERE kind='agent'").fetchone()["id"]
            audit_row = conn.execute(
                "SELECT after_value FROM audit_logs WHERE action='iteration_release_note_update'"
            ).fetchone()
            after = json.loads(audit_row["after_value"])
            self.assertEqual(after["agent_member_id"], agent_id)
            self.assertEqual(after["owner_member_id"], owner_id)
            self.assertEqual(after["version_no"], 1)
            report = json.loads(conn.execute(
                "SELECT completion_report FROM iterations WHERE iteration_no=?", (ITERATION_NO,)
            ).fetchone()["completion_report"])
            self.assertEqual(report["release_note_draft"]["add"], ["订正后新增"])
            snapshot = conn.execute(
                "SELECT snapshot FROM project_overviews WHERE project_id="
                "(SELECT project_id FROM iterations WHERE iteration_no=?)", (ITERATION_NO,)
            ).fetchone()
            self.assertIn("订正后新增", snapshot["snapshot"] if snapshot else "")
        finally:
            conn.close()

    def test_correction_idempotent_replay(self):
        self._seed_released({"add": ["旧说明"], "fix": [], "adjust": [], "text": "旧说明"})
        payload = {"release_note": {"add": ["只改一次"], "fix": [], "adjust": []},
                   "reason": "订正一次"}
        first = self._correct("corr-idem", payload)
        second = self._correct("corr-idem", payload)
        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(second.status_code, 200, second.text)
        self.assertTrue(second.json()["replayed"])
        self.assertEqual(first.json()["data"], second.json()["data"])
        conn = self._db()
        try:
            count = conn.execute("SELECT COUNT(*) AS n FROM iteration_release_note_versions").fetchone()["n"]
            self.assertEqual(count, 1)
        finally:
            conn.close()

    def test_correction_version_conflict(self):
        self._seed_released({"add": ["旧说明"], "fix": [], "adjust": [], "text": "旧说明"})
        response = self._correct("corr-conflict", {
            "release_note": {"add": ["覆盖尝试"], "fix": [], "adjust": []},
            "reason": "并发订正",
            "expected_version_no": 5,
        })
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(response.json()["error"]["code"], "RELEASE_NOTE_VERSION_CONFLICT")
        conn = self._db()
        try:
            note = json.loads(conn.execute(
                "SELECT release_note FROM iterations WHERE iteration_no=?", (ITERATION_NO,)
            ).fetchone()["release_note"])
            self.assertEqual(note["add"], ["旧说明"])
            denied = conn.execute(
                "SELECT COUNT(*) AS n FROM audit_logs WHERE action='iteration_release_note_update_denied'"
            ).fetchone()["n"]
            self.assertEqual(denied, 1)
        finally:
            conn.close()

    def test_correction_requires_reason(self):
        self._seed_released({"add": ["旧说明"], "fix": [], "adjust": [], "text": "旧说明"})
        response = self._correct("corr-no-reason", {
            "release_note": {"add": ["新说明"], "fix": [], "adjust": []},
        })
        self.assertEqual(response.status_code, 400, response.text)
        self.assertEqual(response.json()["error"]["code"], "RELEASE_NOTE_REASON_REQUIRED")

    def test_unauthorized_agent_rejected_and_audited(self):
        self._seed_released({"add": ["旧说明"], "fix": [], "adjust": [], "text": "旧说明"})
        conn = self._db()
        try:
            owner_id = conn.execute("SELECT id FROM members WHERE kind='human'").fetchone()["id"]
            agent_id = conn.execute("SELECT id FROM members WHERE kind='agent'").fetchone()["id"]
            conn.execute("UPDATE members SET roles=? WHERE id=?",
                         (json.dumps(["executor"]), owner_id))
            conn.execute("UPDATE members SET roles=? WHERE id=?",
                         (json.dumps(["agent_member", "executor"]), agent_id))
            conn.commit()
        finally:
            conn.close()
        response = self._correct("corr-forbidden", {
            "release_note": {"add": ["越权尝试"], "fix": [], "adjust": []},
            "reason": "越权订正",
        })
        self.assertEqual(response.status_code, 403, response.text)
        self.assertEqual(response.json()["error"]["code"], "FORBIDDEN")
        conn = self._db()
        try:
            row = conn.execute(
                "SELECT after_value FROM audit_logs WHERE action='iteration_release_note_update_denied'"
            ).fetchone()
            after = json.loads(row["after_value"])
            self.assertEqual(after["code"], "FORBIDDEN")
            self.assertEqual(after["agent_member_id"],
                             conn.execute("SELECT id FROM members WHERE kind='agent'").fetchone()["id"])
            self.assertEqual(after["owner_member_id"],
                             conn.execute("SELECT id FROM members WHERE kind='human'").fetchone()["id"])
        finally:
            conn.close()

    def test_human_rest_endpoint_rejects_agent_credentials(self):
        self._seed_released({"add": ["旧说明"], "fix": [], "adjust": [], "text": "旧说明"})
        response = self.client.post(
            f"/api/iterations/{ITERATION_NO}/release-note",
            json={"release_note": {"add": ["新"], "fix": [], "adjust": []}, "reason": "REST 越权"},
            headers=self.headers,
        )
        self.assertEqual(response.status_code, 403, response.text)
        self.assertEqual(response.json()["error"]["code"], "AGENT_CREDENTIAL_NOT_ALLOWED")


class ReleaseVersionFlexibleTest(unittest.TestCase):
    """WI-itera-0097：发布版本号改为仅记录字段，仅裁剪首尾空白、非空、100 字符上限、同项目字符串相等唯一。"""

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)
        cls.headers = {"Authorization": f"Bearer {TOKEN}"}

    def setUp(self):
        reset_db()
        self._grant_admin()

    def _db(self):
        return connect()

    def _grant_admin(self):
        conn = self._db()
        try:
            owner_id = conn.execute("SELECT id FROM members WHERE kind='human'").fetchone()["id"]
            agent_id = conn.execute("SELECT id FROM members WHERE kind='agent'").fetchone()["id"]
            conn.execute("UPDATE members SET roles=? WHERE id=?",
                         (json.dumps(["executor", "requirement_admin", "project_admin"]), owner_id))
            conn.execute("UPDATE members SET roles=? WHERE id=?",
                         (json.dumps(["agent_member", "executor", "requirement_admin", "project_admin"]), agent_id))
            conn.commit()
        finally:
            conn.close()

    def _seed_dev_done(self, iteration_no=ITERATION_NO, seq=1):
        note = {"add": ["新增：版本号放开"], "fix": [], "adjust": [], "text": "新增：版本号放开"}
        conn = self._db()
        try:
            project_id = conn.execute("SELECT id FROM projects WHERE project_key='itera-test'").fetchone()["id"]
            owner_id = conn.execute("SELECT id FROM members WHERE kind='human'").fetchone()["id"]
            agent_id = conn.execute("SELECT id FROM members WHERE kind='agent'").fetchone()["id"]
            report = json.dumps({"markdown": REPORT, "draft": False, "release_note_draft": note})
            exists = conn.execute("SELECT id FROM iterations WHERE iteration_no=?",
                                  (iteration_no,)).fetchone()
            if exists:
                conn.execute(
                    "UPDATE iterations SET status='DEV_DONE', completion_report=?, release_note=?, "
                    "release_version=NULL, released_at=NULL WHERE iteration_no=?",
                    (report, json.dumps(note), iteration_no),
                )
            else:
                conn.execute(
                    "INSERT INTO iterations(project_id, iteration_no, seq, status, creation_path, "
                    "executor_member_id, executor_owner_member_id, responsible_member_id, "
                    "completion_report, release_note, created_at, updated_at) "
                    "VALUES(?, ?, ?, 'DEV_DONE', 'MANUAL', ?, ?, ?, ?, ?, ?, ?)",
                    (project_id, iteration_no, seq, agent_id, owner_id, owner_id,
                     report, json.dumps(note), _now(), _now()),
                )
            conn.commit()
        finally:
            conn.close()

    def _release(self, version, key, iteration_no=ITERATION_NO):
        return self.client.post("/commands/c3/release", json={
            "iteration_no": iteration_no, "release_version": version,
            "owner_confirmed": True, "owner_confirmation_note": "可以发布",
            "idempotency_key": key,
        }, headers=self.headers)

    def _released_version(self, iteration_no):
        conn = self._db()
        try:
            return conn.execute("SELECT release_version FROM iterations WHERE iteration_no=?",
                                (iteration_no,)).fetchone()["release_version"]
        finally:
            conn.close()

    def test_open_formats_accepted_and_whitespace_stripped(self):
        cases = [
            ("1.13.1", "1.13.1"),
            ("v1.13.1", "v1.13.1"),
            ("1.13", "1.13"),
            ("1.13.1.2", "1.13.1.2"),
            ("2026.12.08", "2026.12.08"),
            ("1.13.1-rc.1", "1.13.1-rc.1"),
            ("1.13.1+build.7", "1.13.1+build.7"),
            ("  1.14.0  ", "1.14.0"),
            ("内测版 第3批", "内测版 第3批"),
        ]
        for index, (raw, expected) in enumerate(cases):
            no = ITERATION_NO if index == 0 else f"IT-test-flex-{index}"
            self._seed_dev_done(no, seq=index + 1)
            response = self._release(raw, f"rel-flex-{index}", no)
            self.assertEqual(response.status_code, 200, f"{raw}: {response.text}")
            self.assertEqual(self._released_version(no), expected)

    def test_empty_and_whitespace_rejected(self):
        self._seed_dev_done()
        for index, value in enumerate(("", "   ")):
            response = self._release(value, f"rel-empty-{index}")
            self.assertEqual(response.status_code, 400, response.text)
            self.assertEqual(response.json()["error"]["code"], "RELEASE_VERSION_REQUIRED")
        self.assertIsNone(self._released_version(ITERATION_NO))

    def test_too_long_rejected_and_100_chars_accepted(self):
        self._seed_dev_done()
        long_value = "版" * 101
        rejected = self._release(long_value, "rel-long")
        self.assertEqual(rejected.status_code, 400, rejected.text)
        self.assertEqual(rejected.json()["error"]["code"], "RELEASE_VERSION_TOO_LONG")
        self.assertIn("100", rejected.json()["error"]["message"])

        self._seed_dev_done("IT-test-length-ok", seq=2)
        accepted = self._release("版" * 100, "rel-len-ok", "IT-test-length-ok")
        self.assertEqual(accepted.status_code, 200, accepted.text)
        self.assertEqual(self._released_version("IT-test-length-ok"), "版" * 100)

    def test_duplicate_same_string_rejected(self):
        self._seed_dev_done()
        first = self._release("1.13.1", "rel-dup-first")
        self.assertEqual(first.status_code, 200, first.text)
        self._seed_dev_done("IT-test-dup", seq=2)
        second = self._release("1.13.1", "rel-dup-second", "IT-test-dup")
        self.assertEqual(second.status_code, 409, second.text)
        self.assertEqual(second.json()["error"]["code"], "RELEASE_VERSION_DUPLICATED")

    def test_similar_strings_coexist(self):
        self._seed_dev_done()
        self.assertEqual(self._release("1.13.1", "rel-coex-1").status_code, 200)
        self._seed_dev_done("IT-test-coex", seq=2)
        second = self._release("1.13.01", "rel-coex-2", "IT-test-coex")
        self.assertEqual(second.status_code, 200, second.text)
        self.assertEqual(self._released_version("IT-test-coex"), "1.13.01")

    def test_v_prefix_coexists(self):
        self._seed_dev_done()
        self.assertEqual(self._release("1.13.1", "rel-v-1").status_code, 200)
        self._seed_dev_done("IT-test-v", seq=2)
        second = self._release("v1.13.1", "rel-v-2", "IT-test-v")
        self.assertEqual(second.status_code, 200, second.text)
        self.assertEqual(self._released_version("IT-test-v"), "v1.13.1")

    def test_historical_three_part_version_readable(self):
        conn = self._db()
        try:
            project_id = conn.execute("SELECT id FROM projects WHERE project_key='itera-test'").fetchone()["id"]
            owner_id = conn.execute("SELECT id FROM members WHERE kind='human'").fetchone()["id"]
            agent_id = conn.execute("SELECT id FROM members WHERE kind='agent'").fetchone()["id"]
            conn.execute(
                "INSERT INTO iterations(project_id, iteration_no, seq, status, creation_path, "
                "executor_member_id, executor_owner_member_id, responsible_member_id, released_at, "
                "released_by, release_mode, release_version, release_note, release_note_adopted, "
                "created_at, updated_at) VALUES(?, 'IT-test-hist', 9, 'RELEASED', 'MANUAL', ?, ?, ?, ?, ?, "
                "'HUMAN', '1.12.0', '{}', 1, ?, ?)",
                (project_id, agent_id, owner_id, owner_id, _now(), owner_id, _now(), _now()),
            )
            conn.commit()
        finally:
            conn.close()
        response = self.client.get("/commands/c3/iterations?iteration_no=IT-test-hist", headers=self.headers)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["data"]["items"][0]["release_version"], "1.12.0")

    def test_c21_accepts_open_format_and_help_example_fixed(self):
        conn = self._db()
        try:
            conn.execute("UPDATE projects SET allow_release_version_fix_proxy=1 WHERE project_key='itera-test'")
            conn.commit()
        finally:
            conn.close()
        self._seed_dev_done()
        self.assertEqual(self._release("1.13.1", "rel-c21-seed").status_code, 200)
        response = self.client.post("/commands/c19/release-version", json={
            "iteration_no": ITERATION_NO, "release_version": " v2.0-rc ",
            "reason": "按项目约定修正", "owner_confirmed": True,
            "owner_confirmation_note": "负责人确认修正", "idempotency_key": "c21-flex",
        }, headers=self.headers)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self._released_version(ITERATION_NO), "v2.0-rc")

        help_resp = self.client.get("/commands", headers=self.headers)
        self.assertEqual(help_resp.status_code, 200, help_resp.text)
        c21 = help_resp.json()["data"]["C19"]
        dumped = json.dumps(c21, ensure_ascii=False)
        self.assertNotIn("MAJOR.MINOR.PATCH", dumped)
        self.assertNotIn("INVALID_RELEASE_VERSION", dumped)

    def test_integrity_error_maps_to_duplicate(self):
        self._seed_dev_done("IT-test-integrity", seq=2)
        conn = self._db()
        try:
            # 用触发器模拟并发竞态：发布更新命中唯一索引时抛 IntegrityError，应转为 409 而非 500。
            conn.execute(
                "CREATE TRIGGER IF NOT EXISTS test_release_dup BEFORE UPDATE ON iterations "
                "WHEN NEW.status='RELEASED' AND NEW.iteration_no='IT-test-integrity' "
                "BEGIN SELECT RAISE(ABORT, 'UNIQUE constraint failed: iterations.project_id, "
                "iterations.release_version'); END;"
            )
            conn.commit()
        finally:
            conn.close()
        try:
            response = self._release("1.13.1", "rel-integrity-dup", "IT-test-integrity")
        finally:
            conn = self._db()
            try:
                conn.execute("DROP TRIGGER IF EXISTS test_release_dup")
                conn.commit()
            finally:
                conn.close()
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(response.json()["error"]["code"], "RELEASE_VERSION_DUPLICATED")


class FeedbackDownstreamTest(unittest.TestCase):
    """WI-itera-0084：反馈列表摘要与详情时间线沿「反馈→条目→迭代→发布」展示下游闭环进度。"""

    @classmethod
    def setUpClass(cls):
        cls.client = TestClient(app)
        cls.headers = {"Authorization": f"Bearer {TOKEN}"}

    def setUp(self):
        reset_db()

    def _db(self):
        return connect()

    def _project_members(self, conn):
        project_id = conn.execute("SELECT id FROM projects WHERE project_key='itera-test'").fetchone()["id"]
        owner_id = conn.execute("SELECT id FROM members WHERE kind='human'").fetchone()["id"]
        return project_id, owner_id

    def _seed_feedback(self, feedback_no="FB-test-0001", promoted_to="REQ-test-0001", status="PROMOTED"):
        conn = self._db()
        try:
            project_id, owner_id = self._project_members(conn)
            now = _now()
            conn.execute(
                "INSERT INTO feedbacks(project_id, feedback_no, seq, title, description, contact, "
                "environment, source, creator_member_id, status, promoted_to, promoted_by, promoted_at, "
                "created_at, updated_at) VALUES(?, ?, 1, '反馈标题', '反馈描述', '客户联系方式', '浏览器 A', "
                "'PUBLIC', ?, ?, ?, ?, ?, ?, ?)",
                (project_id, feedback_no, owner_id, status, promoted_to, owner_id, now, now, now),
            )
            conn.commit()
        finally:
            conn.close()

    def _attach(self, item_no="REQ-test-0001", feedback_no="FB-test-0001"):
        conn = self._db()
        try:
            conn.execute("UPDATE work_items SET source_feedback=? WHERE item_no=?",
                         (feedback_no, item_no))
            owner_id = conn.execute("SELECT id FROM members WHERE kind='human'").fetchone()["id"]
            conn.execute(
                "INSERT INTO evaluations(project_id, target_type, target_no, evaluator_member_id, data, "
                "created_at, updated_at) SELECT id, 'feedback', ?, ?, '{}', ?, ? FROM projects "
                "WHERE project_key='itera-test'",
                (feedback_no, owner_id, _now(), _now()),
            )
            conn.commit()
        finally:
            conn.close()

    def _insert_iteration(self, iteration_no, seq, status, version=None):
        conn = self._db()
        try:
            project_id, owner_id = self._project_members(conn)
            agent_id = conn.execute("SELECT id FROM members WHERE kind='agent'").fetchone()["id"]
            released_at = _now() if status == "RELEASED" else None
            completed_at = _now() if status in ("RELEASED",) else None
            cursor = conn.execute(
                "INSERT INTO iterations(project_id, iteration_no, seq, status, creation_path, "
                "executor_member_id, executor_owner_member_id, responsible_member_id, "
                "completion_confirmed_at, released_at, released_by, release_mode, release_version, "
                "created_at, updated_at) VALUES(?, ?, ?, ?, 'MANUAL', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (project_id, iteration_no, seq, status, agent_id, owner_id, owner_id, completed_at,
                 released_at, owner_id if status == "RELEASED" else None,
                 "HUMAN" if status == "RELEASED" else None, version, _now(), _now()),
            )
            iteration_id = cursor.lastrowid
            conn.commit()
            return iteration_id
        finally:
            conn.close()

    def _insert_item(self, item_no, seq, status, feedback_no="FB-test-0001",
                     iteration_id=None, merged_into=None):
        conn = self._db()
        try:
            project_id, owner_id = self._project_members(conn)
            conn.execute(
                "INSERT INTO work_items(project_id, item_no, seq, type, title, description, domain, "
                "status, source, source_feedback, merged_into, iteration_id, creator_member_id, "
                "owner_member_id, created_at, updated_at) VALUES(?, ?, ?, 'REQ', ?, '条目描述', '测试域', ?, "
                "'MEMBER', ?, ?, ?, ?, ?, ?, ?)",
                (project_id, item_no, seq, f"条目 {item_no}", status, feedback_no, merged_into,
                 iteration_id, owner_id, owner_id, _now(), _now()),
            )
            if iteration_id:
                conn.execute(
                    "INSERT INTO iteration_items(iteration_id, item_no, position, added_at) VALUES(?, ?, ?, ?)",
                    (iteration_id, item_no, seq, _now()),
                )
            conn.commit()
        finally:
            conn.close()

    def _list_feedback(self, headers=None, feedback_no="FB-test-0001"):
        response = self.client.get("/api/projects/itera-test/feedback?page=1&page_size=20",
                                   headers=headers or self.headers)
        self.assertEqual(response.status_code, 200, response.text)
        rows = response.json()["data"]["items"]
        return next(row for row in rows if row["feedback_no"] == feedback_no)

    def _detail(self, headers=None, feedback_no="FB-test-0001"):
        response = self.client.get(f"/api/feedback/{feedback_no}", headers=headers or self.headers)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["data"]

    def test_single_item_summary_and_full_timeline(self):
        self._seed_feedback()
        self._attach()
        row = self._list_feedback()
        downstream = row["downstream"]
        self.assertEqual(downstream["total"], 1)
        self.assertEqual(downstream["published"], 0)
        self.assertEqual(downstream["summary"],
                         "REQ-test-0001 开发中 · 迭代 IT-test-0001（执行中） · 未发布")

        detail = self._detail()
        timeline = detail["downstream"]["timeline"]
        self.assertEqual([node["key"] for node in timeline],
                         ["submit", "evaluate", "promote", "iteration", "dev_done", "release"])
        self.assertTrue(all(node["at"] for node in timeline[:4]))
        self.assertEqual(timeline[4]["state"], "PENDING")
        self.assertEqual(timeline[5]["state"], "PENDING")
        self.assertEqual(timeline[5]["state_text"], "未发布")
        self.assertEqual(len(detail["related_items"]), 1)

    def test_multi_item_aggregate_and_published(self):
        self._seed_feedback(promoted_to="WI-test-0002")
        released_id = self._insert_iteration("IT-test-rel", 5, "RELEASED", version="1.14.0")
        self._insert_item("WI-test-0002", 2, "DONE", iteration_id=released_id)
        self._insert_item("WI-test-0003", 3, "CLOSED")
        row = self._list_feedback()
        downstream = row["downstream"]
        self.assertEqual(downstream["total"], 2)
        self.assertEqual(downstream["published"], 1)
        self.assertTrue(downstream["summary"].startswith("共 2 条，已发布 1 条 · "))
        items = {entry["item_no"]: entry for entry in downstream["items"]}
        self.assertTrue(items["WI-test-0002"]["published"])
        self.assertEqual(items["WI-test-0002"]["release_version"], "1.14.0")
        self.assertEqual(items["WI-test-0003"]["chain_text"], "WI-test-0003 已关闭 · 未发布")

    def test_boundaries_merged_moved_aborted_and_empty(self):
        self._seed_feedback(promoted_to="WI-test-0004")
        self._insert_item("WI-test-0004", 4, "CLOSED", merged_into="WI-test-0009")
        self._insert_item("WI-test-0005", 5, "PENDING")
        aborted_id = self._insert_iteration("IT-test-abort", 6, "ABORTED")
        self._insert_item("WI-test-0006", 6, "PENDING", iteration_id=aborted_id)
        # 模拟中止后条目解绑：保留 iteration_items 但清空 iteration_id。
        conn = self._db()
        try:
            conn.execute("UPDATE work_items SET iteration_id=NULL WHERE item_no='WI-test-0006'")
            conn.commit()
        finally:
            conn.close()
        detail = self._detail()
        entries = {entry["item_no"]: entry for entry in detail["downstream"]["items"]}
        self.assertEqual(entries["WI-test-0004"]["chain_text"], "WI-test-0004 已合并至 WI-test-0009")
        self.assertIn("未排入迭代", entries["WI-test-0005"]["chain_text"])
        self.assertIn("已中止", entries["WI-test-0006"]["chain_text"])
        self.assertIn("未发布", entries["WI-test-0006"]["chain_text"])
        dev_done = next(node for node in entries["WI-test-0006"]["timeline"] if node["key"] == "dev_done")
        self.assertEqual(dev_done["state"], "ABORTED")
        self.assertEqual(dev_done["state_text"], "迭代中止")

        self._seed_feedback(feedback_no="FB-test-empty", promoted_to=None, status="TRIAGING")
        empty = self._detail(feedback_no="FB-test-empty")
        self.assertEqual(empty["downstream"]["summary"], "暂无关联条目")
        self.assertEqual(len(empty["downstream"]["timeline"]), 6)

    def test_readonly_hides_internal_details_but_keeps_progress(self):
        self._seed_feedback()
        self._attach()
        conn = self._db()
        try:
            project_id = conn.execute("SELECT id FROM projects WHERE project_key='itera-test'").fetchone()["id"]
            ro_owner = conn.execute(
                "INSERT INTO members(project_id, kind, name, roles, active, joined_at, created_at) "
                "VALUES(?, 'human', '只读成员', '[]', 1, ?, ?)", (project_id, _now(), _now()),
            ).lastrowid
            conn.execute(
                "INSERT INTO members(project_id, kind, name, owner_member_id, client_id, secret_hash, "
                "roles, active, joined_at, created_at) VALUES(?, 'agent', '只读 Agent', ?, 'agt_ro_test', ?, "
                "?, 1, ?, ?)",
                (project_id, ro_owner, hashlib.sha256(b"ro-secret").hexdigest(),
                 json.dumps(["agent_member"]), _now(), _now()),
            )
            conn.commit()
        finally:
            conn.close()
        ro_headers = {"Authorization": "Bearer agt_ro_test.ro-secret"}
        list_response = self.client.get("/api/projects/itera-test/feedback?page=1&page_size=20",
                                        headers=ro_headers)
        self.assertEqual(list_response.status_code, 200, list_response.text)
        list_data = list_response.json()["data"]
        self.assertFalse(list_data["can_view_internal"])
        row = next(item for item in list_data["items"] if item["feedback_no"] == "FB-test-0001")
        self.assertIn("downstream", row)
        for key in ("contact", "evaluations", "promoted_by", "submitter", "close_reason"):
            self.assertNotIn(key, row)
        detail = self._detail(headers=ro_headers)
        self.assertFalse(detail["can_view_internal"])
        for key in ("contact", "environment", "evaluations", "promoted_by", "submitter", "close_reason"):
            self.assertNotIn(key, detail)
        self.assertTrue(detail["downstream"]["total"] >= 1)
        self.assertNotIn("creator", detail["related_items"][0])
        self.assertNotIn("owner", detail["related_items"][0])


if __name__ == "__main__":
    unittest.main(verbosity=2)
