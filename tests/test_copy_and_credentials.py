"""复制降级与 Agent 凭据可回读契约测试（IT-itera-0022：WI-itera-0122 / 0123 / 0124）。

覆盖：
- 全站复制收敛到唯一入口 copyText：安全上下文走 Clipboard API，否则选中文本并提示手动复制；
  app.js 中不再有其他 navigator.clipboard 直连调用，旧「仅展示一次」类文案全部清除。
- 凭据签发后可由所属自然人再次查看、轮换后取到新值且旧 token 立即失效；其他人不可代查。
- 历史只有哈希的凭据返回 CREDENTIAL_NOT_RECOVERABLE，提示轮换。
- 三处部署/社区文档的镜像标签口径已更正。

运行：python -m pytest tests/test_copy_and_credentials.py
使用临时数据库与临时密钥目录，不触碰 storage/ 下的真实数据。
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
WORK = Path(tempfile.mkdtemp(prefix="itera-copy-cred-"))
os.environ["ITERA_DATA_DIR"] = str(WORK)
os.environ["ITERA_DB_PATH"] = str(WORK / "itera.db")
os.environ["ITERA_UPLOAD_DIR"] = str(WORK / "uploads")
os.environ["ITERA_IMAGE_SIGNING_KEY_PATH"] = str(WORK / ".image-signing-key")
os.environ["ITERA_CREDENTIAL_KEY_PATH"] = str(WORK / ".credential-key")
sys.path.insert(0, str(ROOT / "backend"))

from fastapi.testclient import TestClient  # noqa: E402

from app.auth import hash_secret  # noqa: E402
from app.credential_store import decrypt_secret, encrypt_secret  # noqa: E402
from app.database import connect  # noqa: E402
from app.main import app  # noqa: E402

APP_JS = ROOT / "frontend" / "assets" / "app.js"
PROJECT_KEY = "itera-copy-cred"
NOW = "2026-12-17T00:00:00+00:00"
OWNER_TOKEN = "sess_copy_cred_owner"
OTHER_TOKEN = "sess_copy_cred_other"
AGENT_ID = "agt_copy_cred"
AGENT_SECRET = "copy-cred-secret"
AGENT_TOKEN = f"{AGENT_ID}.{AGENT_SECRET}"
LEGACY_ID = "agt_copy_cred_legacy"
LEGACY_TOKEN = f"{LEGACY_ID}.legacy-secret"

OLD_WORDING = ("只展示一次", "仅展示一次", "只在此刻展示", "关闭弹窗后不再展示", "不再展示明文",
               "关闭后无法", "无法再次查看")


def reset_db() -> None:
    conn = connect()
    try:
        conn.execute("PRAGMA foreign_keys = OFF")
        for table in (
            "iteration_release_note_versions", "iteration_memory_reviews", "iteration_items",
            "iterations", "project_memories", "idempotency_keys", "audit_logs", "notifications",
            "images", "evaluations", "feedbacks", "work_items", "member_exit_records", "members",
            "projects", "strategy_versions", "project_overviews", "sessions", "accounts",
        ):
            conn.execute(f"DELETE FROM {table}")
        conn.execute(
            "INSERT INTO projects(project_key, name, timezone, item_limit, min_fill, created_at) "
            "VALUES(?, ?, 'Asia/Shanghai', 16, 5, ?)",
            (PROJECT_KEY, PROJECT_KEY, NOW),
        )
        project_id = conn.execute("SELECT id FROM projects WHERE project_key = ?", (PROJECT_KEY,)).fetchone()["id"]
        owner_account = conn.execute(
            "INSERT INTO accounts(username, password_hash, display_name, active, created_at) "
            "VALUES('copy_owner', 'x', '凭据主人', 1, ?)",
            (NOW,),
        ).lastrowid
        other_account = conn.execute(
            "INSERT INTO accounts(username, password_hash, display_name, active, created_at) "
            "VALUES('copy_other', 'x', '其他成员', 1, ?)",
            (NOW,),
        ).lastrowid
        for token, account_id in ((OWNER_TOKEN, owner_account), (OTHER_TOKEN, other_account)):
            conn.execute(
                "INSERT INTO sessions(token, account_id, created_at, expires_at) VALUES(?, ?, ?, ?)",
                (token, account_id, NOW, "2099-01-01T00:00:00+00:00"),
            )
        roles = json.dumps(["project_admin", "requirement_admin", "reviewer", "executor"])
        owner_id = conn.execute(
            "INSERT INTO members(project_id, kind, name, account_id, roles, active, joined_at, created_at) "
            "VALUES(?, 'human', '凭据主人', ?, ?, 1, ?, ?)",
            (project_id, owner_account, roles, NOW, NOW),
        ).lastrowid
        conn.execute(
            "INSERT INTO members(project_id, kind, name, account_id, roles, active, joined_at, created_at) "
            "VALUES(?, 'human', '其他成员', ?, ?, 1, ?, ?)",
            (project_id, other_account, roles, NOW, NOW),
        )
        conn.execute(
            "INSERT INTO members(project_id, kind, name, owner_member_id, client_id, secret_hash, secret_encrypted, "
            "roles, active, joined_at, created_at) VALUES(?, 'agent', '已建 Agent', ?, ?, ?, ?, ?, 1, ?, ?)",
            (project_id, owner_id, AGENT_ID, hash_secret(AGENT_SECRET), encrypt_secret(AGENT_SECRET),
             json.dumps(["agent_member", "executor"]), NOW, NOW),
        )
        conn.execute(
            "INSERT INTO members(project_id, kind, name, owner_member_id, client_id, secret_hash, roles, active, "
            "joined_at, created_at) VALUES(?, 'agent', '历史 Agent', ?, ?, ?, ?, 1, ?, ?)",
            (project_id, owner_id, LEGACY_ID, hash_secret("legacy-secret"),
             json.dumps(["agent_member", "executor"]), NOW, NOW),
        )
        conn.commit()
        conn.execute("PRAGMA foreign_keys = ON")
    finally:
        conn.close()


def human_headers(token: str = OWNER_TOKEN) -> dict:
    return {"Authorization": f"Bearer {token}", "X-Project-Key": PROJECT_KEY}


class CopyTextSourceTest(unittest.TestCase):
    """复制降级是前端行为，这里用源码契约锁定入口、降级分支与提示文案。"""

    @classmethod
    def setUpClass(cls) -> None:
        cls.source = APP_JS.read_text(encoding="utf-8")
        start = cls.source.index("function copyText(")
        end = cls.source.index("async function api(", start)
        cls.copy_body = cls.source[start:end]

    def test_single_entry_uses_clipboard_with_secure_context_guard(self) -> None:
        self.assertIn("window.isSecureContext", self.copy_body)
        self.assertIn("navigator.clipboard.writeText(value)", self.copy_body)
        outside = self.source.replace(self.copy_body, "")
        self.assertNotIn("navigator.clipboard.writeText", outside)

    def test_fallback_selects_text_and_prompts_manual_copy(self) -> None:
        self.assertIn("document.execCommand('copy')", self.copy_body)
        self.assertIn("selectNodeContents", self.copy_body)
        self.assertIn("已选中", self.copy_body)
        self.assertIn("请按 Ctrl+C 手动复制", self.copy_body)

    def test_all_known_copy_points_use_copy_text(self) -> None:
        for call in (
            "copyText(releaseNote.text || '', '更新说明')",
            "copyText(result.feedback_url, '反馈地址'",
            "copyText(feedbackUrl, '反馈入口'",
            "copyText(member.credential || '', 'token'",
            "copyText(remoteText, '云端接入配置'",
            "copyText(localText, '本地配置'",
        ):
            self.assertIn(call, self.source)

    def test_credential_view_entry_wired(self) -> None:
        self.assertIn('data-credential="${m.member_id}">查看凭据</button>', self.source)
        self.assertIn("async function viewAgentCredential(", self.source)
        self.assertIn("/credential`", self.source)

    def test_old_one_time_wording_removed(self) -> None:
        for phrase in OLD_WORDING:
            self.assertNotIn(phrase, self.source)


class WordingAndDocsTest(unittest.TestCase):
    def test_backend_notice_no_longer_claims_one_time(self) -> None:
        source = (ROOT / "backend" / "app" / "routers" / "core.py").read_text(encoding="utf-8")
        for phrase in OLD_WORDING:
            self.assertNotIn(phrase, source)
        self.assertIn("查看凭据", source)

    def test_docs_no_longer_claim_one_time(self) -> None:
        for path in (ROOT / "docs").glob("*.md"):
            text = path.read_text(encoding="utf-8")
            for phrase in OLD_WORDING:
                self.assertNotIn(phrase, text, f"{path.name} 仍包含旧表述：{phrase}")

    def test_deploy_docs_mention_1_16_0_stable_tag(self) -> None:
        for name in ("deployment-docker.md", "fnos-deploy.md"):
            text = (ROOT / "docs" / name).read_text(encoding="utf-8")
            self.assertIn("`1.16.0`", text)
            self.assertIn("`1.16.1`", text)
            self.assertIn("1.16.0-beta", text)
            self.assertIn("1.16.2", text)

    def test_community_draft_current_tag(self) -> None:
        text = (ROOT / "docs" / "community-post-draft.md").read_text(encoding="utf-8")
        self.assertIn("当前标签 1.16.2 与 latest", text)
        self.assertIn("1.16.0、1.16.1 为历史稳定标签", text)
        self.assertNotIn("当前标签 1.16.0 与 latest", text)


class CredentialViewApiTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.client = TestClient(app)

    def setUp(self) -> None:
        reset_db()

    def _issue_agent(self) -> dict:
        response = self.client.post(
            f"/api/projects/{PROJECT_KEY}/members/agent",
            json={"name": "回读 Agent", "roles": ["agent_member", "executor"]},
            headers=human_headers(),
        )
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()["data"]

    def test_issued_credential_can_be_viewed_again(self) -> None:
        issued = self._issue_agent()
        self.assertIn("查看凭据", issued["notice"])
        response = self.client.get(
            f"/api/projects/{PROJECT_KEY}/members/{issued['member_id']}/credential",
            headers=human_headers(),
        )
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()["data"]
        self.assertEqual(data["credential"], issued["credential"])
        self.assertIn(issued["credential"], data["mcp_config_text"])
        self.assertIn(issued["credential"], data["mcp_local_config_text"])
        self.assertNotIn("仅展示", data["notice"])

    def test_credential_is_stored_encrypted(self) -> None:
        issued = self._issue_agent()
        secret = issued["credential"].split(".", 1)[1]
        conn = connect()
        try:
            row = conn.execute(
                "SELECT secret_hash, secret_encrypted FROM members WHERE id = ?", (issued["member_id"],)
            ).fetchone()
        finally:
            conn.close()
        self.assertEqual(row["secret_hash"], hash_secret(secret))
        self.assertNotEqual(row["secret_encrypted"], secret)
        self.assertEqual(decrypt_secret(row["secret_encrypted"]), secret)

    def test_rotate_then_view_returns_new_value_and_old_token_invalid(self) -> None:
        issued = self._issue_agent()
        rotated = self.client.post(
            f"/api/projects/{PROJECT_KEY}/members/{issued['member_id']}/rotate-secret",
            json={}, headers=human_headers(),
        )
        self.assertEqual(rotated.status_code, 200, rotated.text)
        new_credential = rotated.json()["data"]["credential"]
        self.assertNotEqual(new_credential, issued["credential"])
        viewed = self.client.get(
            f"/api/projects/{PROJECT_KEY}/members/{issued['member_id']}/credential",
            headers=human_headers(),
        )
        self.assertEqual(viewed.status_code, 200, viewed.text)
        self.assertEqual(viewed.json()["data"]["credential"], new_credential)
        old = self.client.get("/commands/c7", headers={"Authorization": f"Bearer {issued['credential']}"})
        self.assertEqual(old.status_code, 401, old.text)
        fresh = self.client.get("/commands/c7", headers={"Authorization": f"Bearer {new_credential}"})
        self.assertEqual(fresh.status_code, 200, fresh.text)

    def test_other_human_and_agent_cannot_view(self) -> None:
        issued = self._issue_agent()
        path = f"/api/projects/{PROJECT_KEY}/members/{issued['member_id']}/credential"
        other = self.client.get(path, headers=human_headers(OTHER_TOKEN))
        self.assertEqual(other.status_code, 403, other.text)
        self.assertEqual(other.json()["error"]["code"], "NOT_AGENT_OWNER")
        agent = self.client.get(path, headers={"Authorization": f"Bearer {AGENT_TOKEN}"})
        self.assertEqual(agent.status_code, 403, agent.text)

    def test_legacy_hash_only_credential_requires_rotation(self) -> None:
        conn = connect()
        try:
            member_id = conn.execute(
                "SELECT id FROM members WHERE client_id = ?", (LEGACY_ID,)
            ).fetchone()["id"]
        finally:
            conn.close()
        response = self.client.get(
            f"/api/projects/{PROJECT_KEY}/members/{member_id}/credential", headers=human_headers()
        )
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(response.json()["error"]["code"], "CREDENTIAL_NOT_RECOVERABLE")
        rotated = self.client.post(
            f"/api/projects/{PROJECT_KEY}/members/{member_id}/rotate-secret",
            json={}, headers=human_headers(),
        )
        self.assertEqual(rotated.status_code, 200, rotated.text)
        viewed = self.client.get(
            f"/api/projects/{PROJECT_KEY}/members/{member_id}/credential", headers=human_headers()
        )
        self.assertEqual(viewed.status_code, 200, viewed.text)
        self.assertEqual(viewed.json()["data"]["credential"], rotated.json()["data"]["credential"])

    def test_view_writes_audit(self) -> None:
        issued = self._issue_agent()
        self.client.get(
            f"/api/projects/{PROJECT_KEY}/members/{issued['member_id']}/credential", headers=human_headers()
        )
        conn = connect()
        try:
            rows = conn.execute(
                "SELECT object_type, object_id FROM audit_logs WHERE action = 'agent_credential_view'"
            ).fetchall()
        finally:
            conn.close()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["object_type"], "member")
        self.assertEqual(rows[0]["object_id"], str(issued["member_id"]))


if __name__ == "__main__":
    unittest.main()
