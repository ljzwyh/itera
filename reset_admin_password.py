"""重置系统超管密码：python reset_admin_password.py

忘记超管密码时，SSH 登录部署机后执行（容器名按实际部署调整）：
    docker exec itera python /app/reset_admin_password.py

源码运行时在仓库根目录执行：
    python reset_admin_password.py

命令只把超管密码重置为 admin123，并让该账号的现有会话失效；不改用户名、项目与业务数据。
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "backend"))

from app.auth import hash_password  # noqa: E402
from app.common import utcnow  # noqa: E402
from app.config import (  # noqa: E402
    DEFAULT_SUPER_ADMIN_PASSWORD,
    DEFAULT_SUPER_ADMIN_USERNAME,
    SUPER_ADMIN_DISPLAY_NAME,
)
from app.database import init_db, session  # noqa: E402
from app.services.system import system_audit  # noqa: E402


def main() -> int:
    init_db()
    with session() as conn:
        row = conn.execute("SELECT * FROM accounts WHERE system_role = 'super_admin'").fetchone()
        action = "super_admin_ssh_reset"
        if row:
            account_id = int(row["id"])
            username = row["username"]
            conn.execute(
                "UPDATE accounts SET password_hash = ?, active = 1 WHERE id = ?",
                (hash_password(DEFAULT_SUPER_ADMIN_PASSWORD), account_id),
            )
        else:
            # 数据库中没有超管时补建，保证重置命令始终能得到一个可登录的超管。
            clash = conn.execute(
                "SELECT * FROM accounts WHERE username = ?", (DEFAULT_SUPER_ADMIN_USERNAME,)
            ).fetchone()
            if clash:
                account_id = int(clash["id"])
                username = clash["username"]
                conn.execute(
                    "UPDATE accounts SET password_hash = ?, display_name = ?, "
                    "system_role = 'super_admin', active = 1 WHERE id = ?",
                    (hash_password(DEFAULT_SUPER_ADMIN_PASSWORD), SUPER_ADMIN_DISPLAY_NAME, account_id),
                )
                action = "super_admin_promote"
            else:
                cur = conn.execute(
                    "INSERT INTO accounts(username, password_hash, display_name, system_role, active, created_at) "
                    "VALUES(?,?,?,'super_admin',1,?)",
                    (DEFAULT_SUPER_ADMIN_USERNAME, hash_password(DEFAULT_SUPER_ADMIN_PASSWORD),
                     SUPER_ADMIN_DISPLAY_NAME, utcnow()),
                )
                account_id = int(cur.lastrowid)
                username = DEFAULT_SUPER_ADMIN_USERNAME
                action = "super_admin_create"
        conn.execute("DELETE FROM sessions WHERE account_id = ?", (account_id,))
        system_audit(
            conn, account_id, action, "account", str(account_id), None,
            {"username": username, "channel": "ssh_command",
             "reset_at": utcnow(), "default_password": True},
        )
    print(f"超管账号「{username}」的密码已重置为 {DEFAULT_SUPER_ADMIN_PASSWORD}，现有会话已失效。")
    print("请登录后尽快在「系统管理 → 账号」中修改密码。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
