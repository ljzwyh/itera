"""集中配置。所有路径均相对代码位置推导，不硬编码绝对路径。"""

from __future__ import annotations

import os
from pathlib import Path
from urllib.parse import urlsplit

REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_DIR = REPO_ROOT / "backend"
FRONTEND_DIR = REPO_ROOT / "frontend"
DOCS_DIR = REPO_ROOT / "docs"

DATA_DIR = Path(os.environ.get("ITERA_DATA_DIR", REPO_ROOT / "storage")).resolve()
DB_PATH = Path(os.environ.get("ITERA_DB_PATH", DATA_DIR / "itera.db")).resolve()
UPLOAD_DIR = Path(os.environ.get("ITERA_UPLOAD_DIR", DATA_DIR / "uploads")).resolve()

HOST = os.environ.get("ITERA_HOST", "127.0.0.1")
PORT = int(os.environ.get("ITERA_PORT", "8000"))

# 服务版本、Agent 文档版本与对外工具数：C8 身份回显与工具描述共用。
APP_VERSION = "1.4.0"
AGENT_DOC_VERSION = "1.14.4"
AGENT_TOOL_COUNT = 14

SESSION_TTL_HOURS = int(os.environ.get("ITERA_SESSION_TTL_HOURS", "12"))

# 系统超管：每次启动按环境变量同步账号与密码，系统内唯一；缺失时启动给出明确提示。
SUPER_ADMIN_USERNAME = os.environ.get("ITERA_SUPER_ADMIN_USERNAME", "").strip()
SUPER_ADMIN_PASSWORD = os.environ.get("ITERA_SUPER_ADMIN_PASSWORD", "")
# 超管显示名统一为「超管」，不使用具体人名，也不受环境变量覆盖。
SUPER_ADMIN_DISPLAY_NAME = "超管"

# 图片附件：单条最多 6 张、单张不超过 10MB；仅接受常见位图格式。
MAX_IMAGES_PER_OWNER = int(os.environ.get("ITERA_MAX_IMAGES", "6"))
MAX_IMAGE_BYTES = 10 * 1024 * 1024
IMAGE_SIGN_TTL_SECONDS = 15 * 60
IMAGE_THUMB_MAX_EDGE = int(os.environ.get("ITERA_IMAGE_THUMB_EDGE", "1600"))
IMAGE_THUMB_MAX_BYTES = 300 * 1024
IMAGE_SIGNING_KEY_PATH = Path(
    os.environ.get("ITERA_IMAGE_SIGNING_KEY_PATH", DATA_DIR / ".image-signing-key")
).resolve()
PUBLIC_URL_ENV = os.environ.get("ITERA_PUBLIC_URL", "").strip()
PUBLIC_URL = (PUBLIC_URL_ENV or f"http://{HOST}:{PORT}").rstrip("/")


def public_url_issue(raw: str, url: str) -> str | None:
    """检查对外基址是否可用于生成签名链接；返回可诊断提示，None 表示配置正常。"""
    if not raw:
        return (f"未配置 ITERA_PUBLIC_URL，签名链接将使用默认地址 {url}；"
                "该地址可能无法被外网 Agent 访问，请在部署环境显式设置为对外基址（如 https://itera.example.com）。")
    if not (url.startswith("http://") or url.startswith("https://")):
        return f"ITERA_PUBLIC_URL={url} 不是 http(s) 绝对地址，签名链接不可用，请改为可访问的 http(s) 基址。"
    host = (urlsplit(url).hostname or "").lower()
    if host in {"0.0.0.0", "::", "[::]"}:
        return (f"ITERA_PUBLIC_URL={url} 使用通配地址，外网 Agent 无法访问签名链接；"
                "请改为公网域名或对外可访问地址。")
    if host in {"localhost", "127.0.0.1", "::1"}:
        return (f"ITERA_PUBLIC_URL={url} 仅本机可访问，外网 Agent 无法下载签名原图；"
                "请改为公网域名或对外可访问地址。")
    return None


PUBLIC_URL_ISSUE = public_url_issue(PUBLIC_URL_ENV, PUBLIC_URL)

# 兼容旧字段名（公开反馈页仍按这两个常量做提示）。
MAX_SCREENSHOTS = MAX_IMAGES_PER_OWNER
MAX_SCREENSHOT_BYTES = MAX_IMAGE_BYTES

# 写命令并发上限（7.8）
AGENT_CONCURRENCY = 2
PROJECT_CONCURRENCY = 3
