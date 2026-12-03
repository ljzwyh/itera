"""通用工具：时间、JSON、业务异常。"""

from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any


class ApiError(Exception):
    """统一的业务异常，携带内核原因码。"""

    def __init__(self, code: str, message: str, status: int = 400, details: Any = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.details = details


PAGE_SIZE_DEFAULT = 20
PAGE_SIZE_MAX = 100


def page_params(page: int | None, page_size: int | None, *,
                default: int = PAGE_SIZE_DEFAULT, maximum: int = PAGE_SIZE_MAX) -> tuple[int, int]:
    """统一页码与每页条数口径：页码从 1 开始，条数限定在 1..maximum。"""
    try:
        page_no = int(page or 1)
    except (TypeError, ValueError):
        page_no = 1
    try:
        size = int(page_size or default)
    except (TypeError, ValueError):
        size = default
    return max(1, page_no), min(max(1, size), maximum)


def page_meta(total: int, page: int, page_size: int) -> dict:
    total = int(total)
    pages = max(1, (total + page_size - 1) // page_size) if page_size else 1
    return {
        "total": total,
        "page": page,
        "page_size": page_size,
        "pages": pages,
        "has_more": page * page_size < total,
    }


def utcnow() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def parse_time(value: str | None) -> datetime | None:
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


def dump_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def load_json(value: str | None, default: Any) -> Any:
    if not value:
        return default
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return default
