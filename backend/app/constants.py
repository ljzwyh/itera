"""业务常量与中文展示名。界面露出命令名的地方统一使用这里的中文名。"""

from __future__ import annotations

ROLE_ADMIN = "project_admin"
ROLE_REQUIREMENT_ADMIN = "requirement_admin"
ROLE_REVIEWER = "reviewer"
ROLE_EXECUTOR = "executor"
ROLE_AGENT = "agent_member"
ROLE_CONTRIBUTOR = "contributor"

# 项目角色全集、可授予 Agent 的角色与系统级角色。
# 负责人所属自然人可以把自己的 project_admin 授予名下 Agent；Agent 的有效角色仍须与所属自然人当前角色取交集。
ALL_PROJECT_ROLES = (ROLE_ADMIN, ROLE_REQUIREMENT_ADMIN, ROLE_REVIEWER, ROLE_EXECUTOR,
                     ROLE_AGENT, ROLE_CONTRIBUTOR)
AGENT_GRANTABLE_ROLES = (ROLE_ADMIN, ROLE_REQUIREMENT_ADMIN, ROLE_REVIEWER, ROLE_EXECUTOR,
                         ROLE_CONTRIBUTOR)
SYSTEM_ROLES = ("super_admin", "sub_admin")

ROLE_LABELS = {
    ROLE_ADMIN: "项目负责人",
    ROLE_REQUIREMENT_ADMIN: "需求管理员",
    ROLE_REVIEWER: "评审人",
    ROLE_EXECUTOR: "执行成员",
    ROLE_AGENT: "Agent 成员",
    ROLE_CONTRIBUTOR: "提交者",
}

# 历史数据兼容：升级前保存的 observer 值不再生效，读取时统一忽略。
LEGACY_READONLY_ROLES = ("observer",)

FEEDBACK_STATUS_LABELS = {
    "RECEIVED": "已接收",
    "TRIAGING": "评估中",
    "NEED_INFO": "待补充",
    "PROMOTED": "已转正",
    "CLOSED": "已结案",
}

FEEDBACK_TRANSITIONS = {
    "RECEIVED": {"TRIAGING", "CLOSED"},
    "TRIAGING": {"NEED_INFO", "PROMOTED", "CLOSED"},
    "NEED_INFO": {"TRIAGING", "CLOSED"},
    "PROMOTED": set(),
    "CLOSED": set(),
}
FEEDBACK_TERMINAL = {"PROMOTED", "CLOSED"}

# 反馈列表「交付进度」筛选：与详情页下游闭环进度同一套计算，选项固定为这五种，默认「全部」。
DELIVERY_PROGRESS_LABELS = {
    "NOT_STARTED": "未开始",
    "IN_PROGRESS": "进行中",
    "COMPLETED": "已完成",
    "RELEASED": "已发布",
    "ABORTED": "已中止",
}
DELIVERY_PROGRESS_ORDER = ("NOT_STARTED", "IN_PROGRESS", "COMPLETED", "RELEASED", "ABORTED")

CLOSE_REASONS = ["非问题", "无法复现", "重复", "提交方撤回"]

ITEM_STATUS_LABELS = {
    "PENDING": "待处理",
    "SCHEDULED": "已排期",
    "DONE": "已完成",
    "CLOSED": "已关闭",
    "VOIDED": "已作废",
}

ITERATION_STATUS_LABELS = {
    "DRAFT": "草案",
    "PENDING_REVIEW": "待评审",
    "APPROVED": "已通过",
    "IN_EXECUTION": "执行中",
    "DEV_DONE": "研发完成",
    "RELEASED": "已发布",
    "ABORTED": "已中止",
}
OPEN_ITERATION_STATUSES = ("DRAFT", "PENDING_REVIEW", "APPROVED", "IN_EXECUTION", "DEV_DONE")
# 迭代列表 tab 顺序：与状态枚举一致，另加「全部」。
ITERATION_STATUS_ORDER = ("DRAFT", "PENDING_REVIEW", "APPROVED", "IN_EXECUTION",
                          "DEV_DONE", "RELEASED", "ABORTED")
# 发布版本号仅作为记录字段，不限制格式；只裁剪首尾空白、要求非空并限制最大长度。
RELEASE_VERSION_MAX_CHARS = 100

# 反馈与需求/BUG 正文（描述、验收口径）与标题的长度上限：数据库为 TEXT，限制在服务端统一执行。
CONTENT_MAX_CHARS = 20000
TITLE_MAX_CHARS = 200

STAGE_LABELS = {
    "IN_DEV": "开发中",
    "INTEGRATING": "联调自测",
    "READY_RELEASE": "待发布",
}

SOURCE_LABELS = {
    "PUBLIC": "客户反馈",
    "MEMBER": "成员录入",
    "ACCOUNT": "账号提交（非成员）",
    "FEEDBACK": "反馈转正",
    "AGENT": "Agent 代提交",
    # 历史数据兼容：迭代内提交不再写入来源字段，计划内/临时加入改由迭代条目侧标记。
    "ITERATION_MEMBER": "迭代内提交（成员）",
    "ITERATION_AGENT": "迭代内提交（Agent 代提交）",
}

# 实施差异：完成报告里逐条比对「最终实现」与「需求原文」。
IMPL_DIFF_LABELS = {"CONSISTENT": "一致", "DIFF": "差异"}
IMPL_DIFF_PENDING_LABEL = "未填写"

ITEM_TYPE_LABELS = {"REQ": "需求", "BUG": "缺陷"}

# 提交通道与主体类型：服务端按鉴权结果判定，历史数据为空时显示「历史数据（通道未知）」。
CHANNEL_LABELS = {
    "WEB": "网页",
    "NATURAL_API": "自然人接口",
    "MCP": "MCP",
    "PUBLIC": "公开入口",
    "SYSTEM": "系统内部",
}
SUBJECT_TYPE_LABELS = {
    "HUMAN": "自然人",
    "AGENT": "Agent",
    "PUBLIC": "公开访客",
}
CHANNEL_UNKNOWN_LABEL = "历史数据（通道未知）"

QUADRANT_LABELS = {
    "Q1": "Q1 重要且紧急",
    "Q2": "Q2 重要不紧急",
    "Q3": "Q3 紧急不重要",
    "Q4": "Q4 不重要不紧急",
}
PRIORITY_BY_QUADRANT = {"Q1": "P0", "Q2": "P1", "Q3": "P2", "Q4": "P3"}

REASON_LABELS = {
    "SELECTED": "入选",
    "NOT_SELECTED": "未入选",
    "PENDING_INFO": "信息不足",
    "DEFERRED": "推迟",
    "DRAFT_ADDED": "草案追加",
    "SCOPE_ADJUSTED": "评审期间范围调整",
    "PLAN_OUT": "临时加入",
}

REJECT_TYPES = [
    "范围不合理",
    "优先级判定错误",
    "范围与阶段目标不符",
    "前置说明不清",
    "条目信息不足",
    "验收口径不可判定",
    "其他",
]

COMMAND_NAMES = {
    "C1": "池评估",
    "C2": "创建迭代",
    "C3": "执行迭代",
    "C4": "迭代条目登记",
    "C5": "更新进展说明",
    "C6": "项目记忆",
    "C7": "使用教程",
    "C8": "反馈清单查询",
    "C9": "需求/BUG 清单查询",
    "C10": "反馈代提交",
    "C11": "需求/BUG 代提交",
    "C12": "修改条目内容",
    "C13": "通知查询",
    "C14": "迭代条目设计信息完备度检查",
    "C15": "修改迭代目标描述",
    "C16": "反馈转正",
    "C17": "条目生命周期",
    "C18": "移出迭代",
    "C19": "修正发布版本号",
    "C20": "附件上传",
}

# C14 设计信息完备度：阻断程度枚举与展示名。
DESIGN_BLOCKING_LEVELS = ("BLOCKED", "FALLBACK", "NONE")
DESIGN_BLOCKING_LABELS = {
    "BLOCKED": "阻断开发",
    "FALLBACK": "可开发但需兜底",
    "NONE": "无缺口",
}

MEMORY_KINDS = ("constraint", "rule", "lesson", "context")
MEMORY_KIND_LABELS = {
    "constraint": "约束",
    "rule": "规则",
    "lesson": "教训",
    "context": "背景",
}
# 项目介绍：项目记忆中的单例背景条目，用固定标签识别，便于新 Agent 快速建立项目认知。
PROJECT_INTRO_KIND = "context"
PROJECT_INTRO_TAG = "项目介绍"
PROJECT_INTRO_MAX_CHARS = 4000
# 教训与背景由 Agent 提交后立即生效；约束与规则需负责人确认。
MEMORY_AUTO_ACTIVE_KINDS = ("lesson", "context")

MEMORY_STATUSES = ("pending", "active", "superseded", "rejected")
MEMORY_STATUS_LABELS = {
    "pending": "待确认",
    "active": "生效中",
    "superseded": "已被取代",
    "rejected": "已驳回",
}

# 迭代完成后的共享记忆评估结论：PENDING 表示尚未评估（无留痕记录）。
MEMORY_REVIEW_DECISIONS = ("UPDATED", "SKIPPED")
MEMORY_REVIEW_STATUS_LABELS = {
    "PENDING": "待评估",
    "UPDATED": "已评估·已更新",
    "SKIPPED": "已评估·不更新",
}

# 迭代完成报告固定六节骨架；确认与发布前必须齐全。
REPORT_SECTIONS = (
    ("overview", "迭代概述"),
    ("scope", "范围与条目清单"),
    ("design", "产品设计"),
    ("tech", "技术实现"),
    ("testing", "测试与验收"),
    ("risks", "遗留与风险"),
)
REPORT_SECTION_ALIASES = {
    "overview": ("迭代概述", "概述"),
    "scope": ("范围与条目清单", "范围", "条目清单"),
    "design": ("产品设计",),
    "tech": ("技术实现", "技术方案"),
    "testing": ("测试与验收", "测试", "验收"),
    "risks": ("遗留与风险", "遗留", "风险"),
}


def quadrant_of(importance: bool, urgency: bool) -> str:
    if importance and urgency:
        return "Q1"
    if importance:
        return "Q2"
    if urgency:
        return "Q3"
    return "Q4"
