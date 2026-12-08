"""初始化演示数据：python seed_demo.py

幂等：若 DEMO 项目已存在则直接退出。清空演示数据请删除 storage/itera.db 后重跑。
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "backend"))

from app.auth import Principal, hash_password, hash_secret  # noqa: E402
from app.common import dump_json, utcnow  # noqa: E402
from app.config import DATA_DIR, DEFAULT_SUPER_ADMIN_PASSWORD  # noqa: E402
from app.database import init_db, session  # noqa: E402
from app.services import memory as memory_service  # noqa: E402
from app.services import pools  # noqa: E402

PROJECT_KEY = "DEMO"
PASSWORD = "itera123"
AGENT_CLIENT_ID = "agt_demo001"
AGENT_SECRET = "itera-demo-secret"


def _account(conn, username, display_name):
    row = conn.execute("SELECT * FROM accounts WHERE username = ?", (username,)).fetchone()
    if row:
        return row
    now = utcnow()
    cur = conn.execute(
        "INSERT INTO accounts(username, password_hash, display_name, created_at) VALUES(?,?,?,?)",
        (username, hash_password(PASSWORD), display_name, now),
    )
    return conn.execute("SELECT * FROM accounts WHERE id = ?", (cur.lastrowid,)).fetchone()


def _member(conn, project, account, name, roles):
    row = conn.execute(
        "SELECT * FROM members WHERE project_id = ? AND account_id = ?", (project["id"], account["id"])
    ).fetchone()
    if row:
        return row
    cur = conn.execute(
        "INSERT INTO members(project_id, kind, name, account_id, roles, active, created_at) "
        "VALUES(?,?,?,?,?,1,?)",
        (project["id"], "human", name, account["id"], dump_json(roles), utcnow()),
    )
    return conn.execute("SELECT * FROM members WHERE id = ?", (cur.lastrowid,)).fetchone()


def _principal(project, member, is_agent=False):
    return Principal(member=member, project=project, account_id=member["account_id"], is_agent=is_agent)


def main() -> None:
    init_db()
    with session() as conn:
        existing = conn.execute("SELECT * FROM projects WHERE project_key = ?", (PROJECT_KEY,)).fetchone()
        if existing:
            print(f"项目 {PROJECT_KEY} 已存在，跳过初始化。删除 storage/itera.db 可重新生成。")
            return
        now = utcnow()
        cur = conn.execute(
            "INSERT INTO projects(project_key, name, timezone, item_limit, min_fill, created_at) "
            "VALUES(?,?,?,?,?,?)",
            (PROJECT_KEY, "演示项目 · 客户服务平台", "Asia/Shanghai", 16, 5, now),
        )
        project = conn.execute("SELECT * FROM projects WHERE id = ?", (cur.lastrowid,)).fetchone()
        conn.execute(
            "INSERT INTO strategy_versions(project_id, version, item_limit, min_fill, changed_by, created_at) "
            "VALUES(?,?,?,?,?,?)",
            (project["id"], 1, 16, 5, None, now),
        )

        admin_acc = _account(conn, "admin", "张明")
        reviewer_acc = _account(conn, "reviewer", "李静")
        dev_acc = _account(conn, "dev", "王涛")
        qa_acc = _account(conn, "qa", "陈可")

        admin = _member(conn, project, admin_acc, "张明", ["project_admin"])
        reviewer = _member(conn, project, reviewer_acc, "李静", ["reviewer"])
        dev = _member(conn, project, dev_acc, "王涛", ["executor"])
        qa = _member(conn, project, qa_acc, "陈可", ["requirement_admin"])

        agent = conn.execute(
            "INSERT INTO members(project_id, kind, name, owner_member_id, client_id, secret_hash, roles, active, created_at) "
            "VALUES(?,?,?,?,?,?,?,1,?)",
            (project["id"], "agent", "研发 Agent", dev["id"], AGENT_CLIENT_ID, hash_secret(AGENT_SECRET),
             dump_json(["agent_member", "executor"]), now),
        )
        agent_row = conn.execute("SELECT * FROM members WHERE id = ?", (agent.lastrowid,)).fetchone()

        admin_p = _principal(project, admin)
        qa_p = _principal(project, qa)
        dev_p = _principal(project, dev)

        feedbacks = [
            ("导出报表时日期筛选失效", "选择自定义日期范围后，导出的报表仍按默认近 7 天输出。", "客户 A / 138****0001", "Chrome 128 / Windows 11"),
            ("希望支持批量导入客户资料", "目前只能逐条录入客户，销售团队希望用 Excel 批量导入。", "客户 B / 139****0002", "Web 端"),
            ("登录页验证码偶发不显示", "网络较慢时验证码区域为空白，刷新后才能出现。", "客户 C / 137****0003", "Safari 17 / macOS"),
            ("移动端列表字段错位", "在手机浏览器上客户列表的「最近跟进」列与状态列重叠。", "客户 D / 136****0004", "Android Chrome"),
            ("希望增加经营数据看板", "管理层希望首页能看到订单、回款、客户增长的核心指标。", "客户 E / 135****0005", "Web 端"),
            ("导出 PDF 出现中文乱码", "报表导出 PDF 后中文标题显示为方块。", "客户 F / 134****0006", "Chrome 128 / Windows 10"),
            ("消息通知重复推送", "同一条待办提醒在 5 分钟内推送了三次。", "客户 G / 133****0007", "iOS App"),
            ("希望支持多语言界面", "海外团队需要英文界面，最好可以按账号切换。", "客户 H / 132****0008", "Web 端"),
        ]
        fb_rows = []
        for title, desc, contact, env in feedbacks:
            fb = pools.create_feedback(
                conn, project,
                {"title": title, "description": desc, "contact": contact, "environment": env},
                source="PUBLIC",
            )
            fb_rows.append(fb)

        # 已转正的两条反馈
        promoted = pools.promote_feedback(conn, qa_p, conn.execute(
            "SELECT * FROM feedbacks WHERE id = ?", (fb_rows[0]["id"],)).fetchone(), {
                "type": "BUG", "domain": "报表导出", "impact": "MOST", "severity": "HIGH",
                "importance": True, "urgency": True,
                "acceptance": "自定义日期范围内的数据与页面预览一致，导出文件中的日期列可正确筛选。",
                "prereq_note": "需要产品确认默认日期规则",
            })
        pools.promote_feedback(conn, qa_p, conn.execute(
            "SELECT * FROM feedbacks WHERE id = ?", (fb_rows[4]["id"],)).fetchone(), {
                "type": "REQ", "domain": "经营看板", "impact": "MOST", "severity": "MEDIUM",
                "importance": True, "urgency": False,
                "acceptance": "首页展示订单数、回款额、新增客户数三个指标，支持按自然月切换。",
            })

        # 直接进入需求/BUG 池的条目
        items = [
            {"type": "BUG", "title": "登录验证码偶发不显示", "description": "网络较慢时验证码区域空白，刷新后恢复。",
             "domain": "账号与登录", "impact": "SOME", "severity": "HIGH", "importance": True, "urgency": True,
             "acceptance": "在 3G 网络模拟下连续登录 20 次，验证码均能正常显示。"},
            {"type": "BUG", "title": "移动端客户列表字段错位", "description": "手机浏览器上「最近跟进」与状态列重叠。",
             "domain": "客户管理", "impact": "SOME", "severity": "MEDIUM", "importance": False, "urgency": True,
             "acceptance": "375px 宽度下列表各列不重叠、可横向滚动查看完整字段。"},
            {"type": "BUG", "title": "导出 PDF 中文乱码", "description": "PDF 中中文标题显示为方块。",
             "domain": "报表导出", "impact": "MOST", "severity": "HIGH", "importance": True, "urgency": True,
             "acceptance": "导出的 PDF 中中文标题、表头均正常显示，无方块。"},
            {"type": "BUG", "title": "消息通知重复推送", "description": "同一待办提醒 5 分钟内推送三次。",
             "domain": "消息中心", "impact": "MOST", "severity": "MEDIUM", "importance": True, "urgency": False,
             "acceptance": "同一待办在 30 分钟内只推送一次。"},
            {"type": "REQ", "title": "批量导入客户资料", "description": "销售希望用 Excel 批量导入客户。",
             "domain": "客户管理", "impact": "MOST", "severity": "MEDIUM", "importance": True, "urgency": False,
             "acceptance": "支持下载模板、上传 Excel、校验必填项，导入结果可分成功/失败查看。"},
            {"type": "REQ", "title": "经营数据看板", "description": "首页展示订单、回款、客户增长指标。",
             "domain": "经营看板", "impact": "ALL", "severity": "MEDIUM", "importance": True, "urgency": False,
             "acceptance": "首页展示订单数、回款额、新增客户数，支持按月切换。"},
            {"type": "REQ", "title": "界面支持多语言", "description": "海外团队需要英文界面。",
             "domain": "国际化", "impact": "SOME", "severity": "LOW", "importance": False, "urgency": False,
             "acceptance": "账号设置中可切换中/英文，主要页面文案完整翻译。"},
            {"type": "BUG", "title": "页面偶发白屏", "description": "客户反馈偶发白屏，尚未定位到具体页面。",
             "domain": "", "impact": "SOME", "severity": "MEDIUM", "importance": True, "urgency": True,
             "acceptance": ""},
            {"type": "REQ", "title": "客户标签体系", "description": "希望给客户打标签并支持按标签筛选。",
             "domain": "", "impact": "MOST", "severity": "LOW", "importance": False, "urgency": False,
             "acceptance": ""},
        ]
        created_items = []
        for item in items:
            created_items.append(pools.create_work_item(conn, project, qa_p, item, source="MEMBER"))

        # 给部分反馈和工作项补评估，演示 C1 池评估（反馈 / 需求两个 kind）的产出形态
        pools.evaluate(conn, qa_p, "feedback", fb_rows[1]["feedback_no"], {
            "conclusion": "可复现，需求成立", "reproduced": False,
            "completeness_check": {"type": "REQ", "domain": "客户管理", "acceptance": "可导入 1000 行以内 Excel"},
            "risk": "大文件上传与字段映射需额外设计",
        })
        pools.evaluate(conn, dev_p, "work_item", created_items[7]["item_no"], {
            "conclusion": "信息不足，需补充复现步骤", "reproduced": False,
            "missing": ["复现页面", "浏览器版本", "发生时间"],
        })

        # 给一条反馈标记为待补充，演示状态流转
        conn.execute("UPDATE feedbacks SET status = 'NEED_INFO' WHERE id = ?", (fb_rows[7]["id"],))

        # 项目记忆：教训/背景立即生效，约束/规则待确认；含一条已被取代的旧条目
        agent_p = _principal(project, agent_row, is_agent=True)
        memory_service.propose(conn, admin_p, {
            "kind": "context",
            "content": "客户服务平台面向中小企业销售团队，核心链路为客户录入、跟进与报表导出。",
            "tags": ["客户管理", "报表导出"],
        })
        old_lesson = memory_service.propose(conn, dev_p, {
            "kind": "lesson",
            "content": "导出问题先排查浏览器缓存。",
            "tags": ["报表导出"],
            "source_item": created_items[2]["item_no"],
        })
        memory_service.propose(conn, agent_p, {
            "kind": "lesson",
            "content": "导出类问题先核对日期范围与模板版本，再定位代码；缓存只是次要因素。",
            "tags": ["报表导出", "排查顺序"],
            "source_item": created_items[2]["item_no"],
            "supersedes": old_lesson["memory"]["memory_no"],
        })
        memory_service.propose(conn, qa_p, {
            "kind": "constraint",
            "content": "单次迭代条目数量不设上下限，规模由人与 Agent 自行判断，系统不做硬性拦截。",
            "tags": ["迭代", "规模"],
        })
        memory_service.propose(conn, agent_p, {
            "kind": "rule",
            "content": "所有 BUG 类条目必须写明可复现步骤与可判定的验收口径。",
            "tags": ["缺陷", "验收"],
        })

        memory_service.update_overview(conn, admin_p, {
            "focus": "打通客户录入与报表导出的主链路，先修稳定性问题。",
            "risks": "报表导出依赖的模板版本尚未统一；移动端浏览器兼容性测试覆盖不足。",
            "milestone": "本轮迭代发布后一周内，客户投诉量下降一半。",
        })

        cred = DATA_DIR / "demo-agent-token.txt"
        cred.write_text(
            "演示 Agent 凭据（仅用于本地演示）\n"
            f"client_id: {AGENT_CLIENT_ID}\n"
            f"token: {AGENT_CLIENT_ID}.{AGENT_SECRET}\n"
            f"owner: 王涛（dev / {PASSWORD}）\n",
            encoding="utf-8",
        )

        print("演示数据初始化完成")
        print(f"项目: {PROJECT_KEY}（{project['name']}）")
        print(f"初始账号: admin 张明（首次启动后即为超管，密码 {DEFAULT_SUPER_ADMIN_PASSWORD}） / "
              f"reviewer 李静 / dev 王涛 / qa 陈可（密码均为 {PASSWORD}）")
        print(f"Agent token: {AGENT_CLIENT_ID}.{AGENT_SECRET}（已写入 {cred}）")
        print(f"反馈 {len(fb_rows)} 条，工作项 {len(created_items)} 条，其中已转正 2 条")
        mem = memory_service.list_memories(conn, project["id"])
        print(f"项目记忆 {mem['total']} 条（生效 {mem['counts']['active']} / 待确认 {mem['counts']['pending']} / "
              f"已被取代 {mem['counts']['superseded']}），进度概览人工字段已填写")
        print(f"当前 Agent 成员 id: {agent_row['id']}")


if __name__ == "__main__":
    main()
