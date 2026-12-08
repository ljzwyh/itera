"""完整链路演示：python demo_flow.py [base_url]

演示顺序：提交反馈 → 评估 → 转正 → 组成迭代 → 评审 → Agent 接取 →
临时加入条目 → 进展 → 所属人确认 → 研发完成（提交 Markdown 完成报告）→ 发布 → 报告修订。
运行前请先启动后端并执行 seed_demo.py。
"""

from __future__ import annotations

import sys
import uuid

import httpx

BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
PROJECT = "DEMO"
AGENT_TOKEN = "agt_demo001.itera-demo-secret"
PASSWORD = "itera123"
# 演示账号 admin 在首次启动后即为系统超管，密码为超管默认值。
ADMIN_PASSWORD = "admin123"
client = httpx.Client(base_url=BASE, timeout=30)


def ok(response: httpx.Response) -> dict:
    response.raise_for_status()
    payload = response.json()
    if not payload.get("ok"):
        raise RuntimeError(payload)
    return payload["data"]


def login(username: str, password: str = PASSWORD) -> dict:
    data = ok(client.post("/api/auth/login", json={"username": username, "password": password}))
    return {"Authorization": f"Bearer {data['token']}", "X-Project-Key": PROJECT}


def human(headers: dict, method: str, path: str, **kwargs):
    return ok(client.request(method, path, headers=headers, **kwargs))


def agent(method: str, path: str, body: dict | None = None):
    headers = {"Authorization": f"Bearer {AGENT_TOKEN}"}
    response = client.request(method, path, headers=headers, json=body)
    payload = response.json()
    if not payload.get("ok"):
        raise RuntimeError(f"{path} -> {payload}")
    return payload


def key() -> str:
    return uuid.uuid4().hex


def step(text: str) -> None:
    print(f"\n== {text}")


def main() -> None:
    admin = login("admin", ADMIN_PASSWORD)
    reviewer = login("reviewer")
    dev = login("dev")
    members = human(admin, "GET", f"/api/projects/{PROJECT}/members")
    dev_id = next(m["member_id"] for m in members if m["name"] == "王涛")

    step("1. 客户通过公开反馈入口提交问题")
    feedback = ok(client.post(f"/api/public/feedback/{PROJECT}", json={
        "title": "收藏的筛选条件刷新后丢失",
        "description": "在客户列表保存筛选条件后刷新页面，之前保存的条件全部被重置。",
        "contact": "演示客户 / 131****0009",
        "environment": "Chrome 128 / Windows 11",
    }))
    print("反馈编号:", feedback["feedback_no"])

    step("2. Agent C1 池评估（反馈池）")
    c1 = agent("POST", "/commands/c1", {
        "kind": "FEEDBACK",
        "items": [{
            "feedback_no": feedback["feedback_no"],
            "evaluation": {"conclusion": "可复现，属缺陷", "reproduced": True,
                           "completeness_check": {"type": "BUG", "domain": "客户管理",
                                                  "acceptance": "保存筛选条件后刷新，条件仍保留"}},
        }],
        "idempotency_key": key(),
    })
    print("C1 返回评估数:", len(c1["data"]["results"][0]["evaluations"]))

    step("3. 需求管理员转正为 BUG 池条目")
    promoted = human(admin, "POST", f"/api/feedback/{feedback['feedback_no']}/promote", json={
        "type": "BUG", "domain": "客户管理", "impact": "MOST", "severity": "HIGH",
        "importance": True, "urgency": True,
        "acceptance": "保存筛选条件后刷新页面，条件仍保留并可正常应用。",
    })
    print("转正条目:", promoted["work_item"]["item_no"])

    step("4. Agent C2 创建迭代草案")
    c3 = agent("POST", "/commands/c2", {
        "goal_period": "演示迭代 · 第 1 周",
        "idempotency_key": key(),
    })
    iteration_no = c3["data"]["iteration_no"]
    print("迭代:", iteration_no, "条目数:", c3["data"]["counts"]["total"],
          "未入选说明:", len(c3["data"]["draft_notes"]))

    step("5. 提交评审（不指定评审人）")
    human(admin, "POST", f"/api/iterations/{iteration_no}/submit-review", json={})
    print("由具备评审权限的成员评审（示例：李静）")

    step("6. 评审通过")
    approved = human(reviewer, "POST", f"/api/iterations/{iteration_no}/review",
                     json={"decision": "APPROVE", "comment": "范围与阶段目标一致，同意进入执行。"})
    print("迭代状态:", approved["status_label"])

    step("7. Agent C6 沉淀教训（提交即生效）")
    c7_lesson = agent("POST", "/commands/c6", {
        "kind": "lesson",
        "content": "客户列表筛选条件必须与账号绑定存储，刷新后从服务端恢复。",
        "tags": ["客户管理", "筛选"],
        "source_iteration": iteration_no,
        "idempotency_key": key(),
    })
    print("记忆:", c7_lesson["data"]["memory"]["memory_no"],
          "状态:", c7_lesson["data"]["memory"]["status_label"],
          "立即生效:", c7_lesson["data"]["effective"])

    step("8. Agent C6 提交规则，负责人确认后生效")
    proposed = agent("POST", "/commands/c6", {
        "kind": "rule",
        "content": "筛选类问题在修复后必须补一条刷新恢复的回归用例。",
        "tags": ["客户管理", "回归"],
        "idempotency_key": key(),
    })
    memory_no = proposed["data"]["memory"]["memory_no"]
    print("记忆:", memory_no, "状态:", proposed["data"]["memory"]["status_label"],
          "待确认数:", proposed["data"]["pending_count"])
    confirmed = human(admin, "POST", f"/api/memories/{memory_no}/confirm")
    print("确认后状态:", confirmed["memory"]["status_label"],
          "剩余待确认:", confirmed["pending_count"])

    step("9. Agent C3 接取迭代")
    taken = agent("POST", "/commands/c3/take", {"iteration_no": iteration_no, "idempotency_key": key()})
    pack = taken["data"]["pack"]
    print("任务包条目数:", pack["item_count"], "执行主理: 研发 Agent（负责人 王涛）")
    print("随任务下发记忆:", len(pack["memories"]), "条，截断:", pack["memory_meta"]["truncated"],
          "规则:", pack["memory_meta"]["rule"])
    print("概览当前重心:", pack["progress_overview"]["manual"]["focus"])
    assert any(m["memory_no"] == memory_no for m in pack["memories"]), "确认后的规则应随任务下发"

    step("10. Agent C4 登记临时加入条目")
    c5 = agent("POST", "/commands/c4", {
        "iteration_no": iteration_no, "type": "BUG",
        "title": "客户详情页导出按钮无响应",
        "description": "与负责人沟通后确认：客户详情页点击导出无任何反馈。",
        "domain": "客户管理", "acceptance": "点击导出后 3 秒内生成文件并开始下载。",
        "conversation_summary": "王涛反馈客户详情页导出按钮点击后无响应，需在本轮一并修复。",
        "idempotency_key": key(),
    })
    print("新增条目:", c5["data"]["item"]["item_no"], c5["data"]["item"]["source_label"])

    step("11. Agent C5 更新一句话进展")
    c6 = agent("POST", "/commands/c5", {
        "iteration_no": iteration_no, "progress": "主链路开发完成，联调自测中，仅剩导出按钮问题待修。",
        "idempotency_key": key(),
    })
    print("进展:", c6["data"]["progress"], "上一句:", c6["data"]["previous_progress"])

    step("12. Agent C3 SUBMIT_REPORT 一次提交完成报告、更新说明草稿与记忆评估")
    report_md = """# 迭代概述

本轮围绕客户列表与报表导出完成 5 个计划内条目与 1 个临时加入条目，目标周期为第 20 周，全部条目已关闭并完成验收。

# 范围与条目清单

- 计划内：客户列表筛选、导出日期范围、导出 PDF 中文乱码、导出按钮无响应、移动端列宽
- 临时加入：客户详情页导出入口的加载反馈
- 未纳入：报表模板自定义（留待下一轮）

# 产品设计

- 筛选条件与账号绑定，刷新后从服务端恢复
- 导出入口统一放在列表右上角，失败时就地提示原因
- 移动端列宽按字段优先级折叠，避免重叠

# 技术实现

- 查询接口增加 `date_from` / `date_to` 参数并做时区归一
- PDF 渲染改用内嵌中文字体，移除对系统字体的依赖
- 导出任务下沉到后端队列，前端只轮询状态
- 新增 `customer_export` 审计事件

# 测试与验收

- 覆盖 3 个浏览器的筛选与导出主链路
- 回归 12 条历史缺陷用例，全部通过
- 产品验收：王涛，2026-11-16

# 遗留与风险

- 报表模板自定义未纳入本轮，下一轮排期
- 大批量导出（>5 万行）耗时仍偏高，需后续优化
"""
    items_diff = [
        {"item_no": item["item_no"], "diff": "CONSISTENT", "note": ""}
        for item in [*pack["items"], c5["data"]["item"]]
    ]
    c4 = agent("POST", "/commands/c3/submit-report", {
        "iteration_no": iteration_no,
        "completion_report": {"markdown": report_md},
        "items_diff": items_diff,
        "release_note": {
            "add": ["新增客户详情页导出入口的加载反馈"],
            "fix": ["修复自定义日期筛选失效", "修复导出 PDF 中文乱码", "修复导出按钮无响应"],
            "adjust": ["调整移动端客户列表列宽，避免字段重叠"],
        },
        "memory_review": {
            "decision": "UPDATED",
            "memory_nos": [c7_lesson["data"]["memory"]["memory_no"], memory_no],
            "reason": "本轮沉淀了导出排查教训并提交了缺陷验收规则",
        },
        "idempotency_key": key(),
    })
    print("草稿状态:", c4["data"]["iteration"]["status_label"],
          "· 迭代状态不变 · 报告草稿:", c4["data"]["draft"],
          "字数:", c4["data"]["report_chars"], "缺节:", c4["data"]["missing_sections"] or "无")

    step("13. 责任主理确认研发完成（唯一一次状态变更）")
    confirmed = human(dev, "POST", f"/api/iterations/{iteration_no}/confirm-completion")
    print("确认人:", confirmed["completion"]["confirmed_by"]["name"],
          "状态:", confirmed["status_label"], "阶段:", confirmed["stage_label"])
    print("报告已定稿:", not confirmed["report_meta"]["draft"],
          "条目数:", confirmed["counts"]["total"])
    print("更新说明纯文本:\n" + confirmed["release_note"]["content"]["text"])

    step("14. 项目管理员发布并登记发布版本号，迭代闭环")
    released = human(admin, "POST", f"/api/iterations/{iteration_no}/release",
                     json={"release_version": "1.0.0"})
    print("迭代状态:", released["status_label"], "发布时间:", released["release"]["released_at"],
          "版本:", released["release"]["version"])

    step("15. 追加一次报告修订，原文保留")
    fetched = human(admin, "GET", f"/api/iterations/{iteration_no}/report")
    print("报告字数:", fetched["chars"], "缺节:", fetched["missing_sections"] or "无",
          "已修订:", len(fetched["revisions"]))
    revised = human(admin, "POST", f"/api/iterations/{iteration_no}/report/revisions", json={
        "markdown": fetched["markdown"] + "\n> 修订补充：发布后持续观察导出失败率，超过 1% 回滚。\n",
        "diff_note": "补充发布后的监控口径与回滚阈值",
    })
    print("修订后记录数:", len(revised["revisions"]),
          "原文保留:", revised["original_markdown"] == report_md,
          "最新字数:", revised["chars"])
    raw_response = client.get(f"/api/iterations/{iteration_no}/report/raw", headers=admin)
    raw_response.raise_for_status()
    print("原文下载长度:", len(raw_response.text), "首行:", raw_response.text.splitlines()[0])

    step("16. 校验：项目当前无执行中迭代，概览已随发布刷新")
    overview = human(admin, "GET", f"/api/projects/{PROJECT}/overview")
    print("当前活跃迭代:", overview["current_iteration"])
    progress = human(admin, "GET", f"/api/projects/{PROJECT}/progress-overview")
    print("最近发布:", [row["iteration_no"] for row in progress["snapshot"]["recent_releases"]])
    print("活跃迭代数:", progress["snapshot"]["open_iteration_count"],
          "池内积压:", progress["snapshot"]["backlog_count"])
    assert any(row["iteration_no"] == iteration_no for row in progress["snapshot"]["recent_releases"]), \
        "发布后概览应刷新并包含本次迭代"
    print("\n完整链路演示通过。")


if __name__ == "__main__":
    main()
