"""C14 迭代条目设计信息完备度检查（只读）。

按四个维度逐条评估迭代内条目，输出缺口、阻断程度与补齐建议：
- 用户/场景/期望：是否说明谁在什么场景下要解决什么；
- 边界条件：是否覆盖空值、异常、超时、并发、权限、失败重试等；
- 验收口径：是否给出可判定的完成标准；
- 依赖与影响面：是否填写功能域、影响范围与前置依赖。

只做 SELECT，不修改任何条目，也不写审计。
"""

from __future__ import annotations

import sqlite3

from ..constants import (
    DESIGN_BLOCKING_LABELS,
    ITEM_TYPE_LABELS,
    ITERATION_STATUS_LABELS,
)

DIMENSION_LABELS = {
    "user_scenario_expectation": "用户/场景/期望",
    "boundary_conditions": "边界条件",
    "acceptance": "验收口径",
    "dependencies_impact": "依赖与影响面",
}
DIMENSION_STATUS_LABELS = {"complete": "完整", "partial": "部分缺失", "missing": "缺失"}

# 三要素标记：Agent 代提交会把【补齐信息】附在描述末尾；人工条目也可能写这些词。
USER_MARKERS = ("用户", "user_role")
SCENARIO_MARKERS = ("场景", "scenario")
EXPECTATION_MARKERS = ("期望", "expectation")

BOUNDARY_KEYWORDS = (
    "边界", "异常", "空值", "为空", "超时", "并发", "权限", "失败", "重试",
    "幂等", "重复", "兼容", "降级", "兜底", "限制", "弱网", "校验", "冲突",
    "上限", "下限", "极端",
)

VALID_IMPACTS = {"SINGLE", "SOME", "MOST", "ALL"}
VALID_SEVERITIES = {"LOW", "MEDIUM", "HIGH", "BLOCKER"}


def _has_any(text: str, words: tuple[str, ...]) -> bool:
    lower = text.lower()
    return any(word.lower() in lower for word in words)


def _dimension(status: str, gaps: list[str], suggestions: list[str],
               evidence: dict | None = None) -> dict:
    data = {
        "label": None,
        "status": status,
        "status_label": DIMENSION_STATUS_LABELS.get(status, status),
        "gaps": gaps,
        "suggestions": suggestions,
    }
    if evidence is not None:
        data["evidence"] = evidence
    return data


def _check_user_scenario_expectation(item: sqlite3.Row, detail: bool) -> dict:
    description = str(item["description"] or "")
    summary = str(item["agent_summary"] or "")
    haystack = f"{description}\n{summary}"
    found = {
        "user": _has_any(haystack, USER_MARKERS),
        "scenario": _has_any(haystack, SCENARIO_MARKERS),
        "expectation": _has_any(haystack, EXPECTATION_MARKERS),
    }
    missing = [name for name, ok in found.items() if not ok]
    labels = {"user": "用户", "scenario": "场景", "expectation": "期望"}
    gaps: list[str] = []
    suggestions: list[str] = []
    if not missing:
        status = "complete"
    elif len(description.strip()) >= 80:
        status = "partial"
        gaps.append("未按用户/场景/期望三要素结构化：" + "、".join(labels[n] for n in missing))
        suggestions.append("按「用户是谁 / 什么场景 / 要解决什么」补齐三要素，或说明为何不适用")
    else:
        status = "missing"
        gaps.append("缺少用户/场景/期望：" + "、".join(labels[n] for n in missing))
        suggestions.append("补齐用户、场景与期望，否则无法判断要做什么")
    data = _dimension(status, gaps, suggestions)
    data["label"] = DIMENSION_LABELS["user_scenario_expectation"]
    if detail:
        data["evidence"] = {
            "user": found["user"], "scenario": found["scenario"], "expectation": found["expectation"],
            "description_chars": len(description.strip()),
        }
    return data


def _check_boundary_conditions(item: sqlite3.Row, detail: bool) -> dict:
    description = str(item["description"] or "")
    acceptance = str(item["acceptance"] or "")
    matched = [word for word in BOUNDARY_KEYWORDS if word in f"{description}\n{acceptance}"]
    if matched:
        status = "complete"
        gaps: list[str] = []
        suggestions: list[str] = []
    else:
        status = "missing"
        gaps = ["未说明边界或异常条件"]
        suggestions = ["补充空值、超时、并发、权限、失败重试等边界条件，或注明由通用兜底策略覆盖"]
    data = _dimension(status, gaps, suggestions)
    data["label"] = DIMENSION_LABELS["boundary_conditions"]
    if detail:
        data["evidence"] = {"matched_keywords": matched[:8]}
    return data


def _check_acceptance(item: sqlite3.Row, detail: bool) -> dict:
    text = str(item["acceptance"] or "").strip()
    if not text:
        status = "missing"
        gaps = ["缺少验收口径"]
        suggestions = ["补充可判定的验收标准，至少覆盖正常路径与一个异常路径"]
    elif len(text) < 15:
        status = "partial"
        gaps = [f"验收口径过短（{len(text)} 字），难以判定是否完成"]
        suggestions = ["把验收口径写成可执行、可观察的判定条件"]
    else:
        status = "complete"
        gaps = []
        suggestions = []
    data = _dimension(status, gaps, suggestions)
    data["label"] = DIMENSION_LABELS["acceptance"]
    if detail:
        data["evidence"] = {"chars": len(text), "preview": text[:80]}
    return data


def _check_dependencies_impact(item: sqlite3.Row, detail: bool) -> dict:
    domain = str(item["domain"] or "").strip()
    impact = str(item["impact"] or "").strip().upper()
    severity = str(item["severity"] or "").strip().upper()
    prereq_note = str(item["prereq_note"] or "").strip()
    gaps: list[str] = []
    suggestions: list[str] = []
    status = "complete"
    if not domain:
        gaps.append("未填写功能域")
        suggestions.append("补充功能域，便于判断影响范围与责任人")
        status = "partial"
    if impact not in VALID_IMPACTS:
        gaps.append("未标注影响面")
        suggestions.append("补充影响面（单点 / 部分 / 多数 / 全部）")
        status = "partial"
    if severity not in VALID_SEVERITIES:
        gaps.append("未标注严重度")
        suggestions.append("补充严重度（低 / 中 / 高 / 阻断）")
        status = "partial"
    data = _dimension(status, gaps, suggestions)
    data["label"] = DIMENSION_LABELS["dependencies_impact"]
    if detail:
        data["evidence"] = {
            "domain": domain or None,
            "impact": impact or None,
            "severity": severity or None,
            "prereq_note": prereq_note or None,
        }
    return data


def _evaluate_item(item: sqlite3.Row, detail: bool) -> dict:
    description = str(item["description"] or "").strip()
    dimensions = {
        "user_scenario_expectation": _check_user_scenario_expectation(item, detail),
        "boundary_conditions": _check_boundary_conditions(item, detail),
        "acceptance": _check_acceptance(item, detail),
        "dependencies_impact": _check_dependencies_impact(item, detail),
    }

    blocking_reasons: list[str] = []
    fallback_reasons: list[str] = []
    if len(description) < 20:
        blocking_reasons.append("描述过短，无法判断可直接开发所需的信息")
    for key, dim in dimensions.items():
        if dim["status"] == "missing":
            if key in ("user_scenario_expectation", "acceptance"):
                blocking_reasons.append(f"{dim['label']}缺失")
            else:
                fallback_reasons.append(f"{dim['label']}缺失")
        elif dim["status"] == "partial":
            fallback_reasons.append(f"{dim['label']}部分缺失")

    if blocking_reasons:
        level = "BLOCKED"
    elif fallback_reasons:
        level = "FALLBACK"
    else:
        level = "NONE"

    gaps: list[str] = []
    suggestions: list[str] = []
    for dim in dimensions.values():
        gaps.extend(dim["gaps"])
        suggestions.extend(dim["suggestions"])
    if blocking_reasons:
        gaps = blocking_reasons + gaps
    # 去重并保持顺序
    gaps = list(dict.fromkeys(gaps))
    suggestions = list(dict.fromkeys(suggestions))

    if level == "BLOCKED":
        suggestions = ["先补齐阻断项，再提交评审或进入执行"] + suggestions
    elif level == "FALLBACK":
        suggestions = ["可进入开发，但需为缺失项约定兜底方案并在任务包中注明"] + suggestions

    return {
        "item_no": item["item_no"],
        "title": item["title"],
        "type": item["type"],
        "type_label": ITEM_TYPE_LABELS.get(item["type"], item["type"]),
        "dimensions": dimensions,
        "gaps": gaps,
        "blocking_level": level,
        "blocking_label": DESIGN_BLOCKING_LABELS[level],
        "suggestions": suggestions,
    }


def check_iteration(conn: sqlite3.Connection, iteration: sqlite3.Row,
                    detail_level: str = "DETAIL") -> dict:
    """返回迭代内全部条目的设计信息检查结果；不写库。"""
    detail = str(detail_level or "DETAIL").strip().upper() not in ("SUMMARY", "摘要")
    rows = conn.execute(
        "SELECT wi.* FROM iteration_items ii "
        "JOIN work_items wi ON wi.item_no = ii.item_no AND wi.iteration_id = ii.iteration_id "
        "WHERE ii.iteration_id = ? ORDER BY ii.position ASC, ii.id ASC",
        (iteration["id"],),
    ).fetchall()
    items = [_evaluate_item(row, detail) for row in rows]
    counts = {"total": len(items), "BLOCKED": 0, "FALLBACK": 0, "NONE": 0}
    for item in items:
        counts[item["blocking_level"]] += 1
    return {
        "iteration_no": iteration["iteration_no"],
        "iteration_status": iteration["status"],
        "iteration_status_label": ITERATION_STATUS_LABELS.get(iteration["status"], iteration["status"]),
        "goal_period": iteration["goal_period"],
        "detail_level": "DETAIL" if detail else "SUMMARY",
        "total": counts["total"],
        "counts": counts,
        "items": items,
        "brief": (
            f"迭代 {iteration['iteration_no']} 共 {counts['total']} 条："
            f"阻断开发 {counts['BLOCKED']} 条、可开发但需兜底 {counts['FALLBACK']} 条、"
            f"无缺口 {counts['NONE']} 条。"
        ),
    }
