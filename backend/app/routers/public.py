"""对外反馈入口：客户无需登录，只提交问题与截图。"""

from __future__ import annotations

import hashlib
import hmac
import io
import re
import sqlite3
import zipfile
from datetime import datetime, timedelta, timezone
from functools import lru_cache
from pathlib import Path

from fastapi import APIRouter, Depends, Request
from fastapi.responses import FileResponse, Response

from ..common import ApiError, dump_json, utcnow
from ..config import DOCS_DIR, FRONTEND_DIR, MAX_IMAGES_PER_OWNER, REPO_ROOT
from ..database import get_db
from ..presenters import feedback_row
from ..services import images as image_service
from ..services import pools
from ..store import get_feedback

router = APIRouter()

AGENT_GUIDE_FILE = DOCS_DIR / "agent-onboarding.md"
MCP_ADAPTER_DIR = REPO_ROOT / "mcp_adapter"
MCP_SERVER_FILE = MCP_ADAPTER_DIR / "server.py"
MCP_REQUIREMENTS_FILE = MCP_ADAPTER_DIR / "requirements.txt"
MCP_TEMPLATE_FILE = MCP_ADAPTER_DIR / "mcp_config.example.json"
MCP_LOCAL_TEMPLATE_FILE = MCP_ADAPTER_DIR / "mcp_config.local.example.json"


def _sha256(blob: bytes) -> str:
    return hashlib.sha256(blob).hexdigest()


def _adapter_version() -> str:
    match = re.search(r'^__version__\s*=\s*"([^"]+)"', MCP_SERVER_FILE.read_text(encoding="utf-8"), re.M)
    return match.group(1) if match else "0.0.0"


def _local_readme(version: str, server_sha256: str) -> str:
    return f"""# itera MCP 本地适配器 v{version}

- `server.py` sha256：`{server_sha256}`
- 适用场景：离线环境，或需要自行修改协议适配层。
- 推荐做法：优先使用远程模式（客户端只填地址与 token，无需分发本包）。

## 放哪

解压到任意目录，例如 `<ITERA_ROOT>/mcp_adapter`，保持 `server.py`、`requirements.txt` 与配置文件在同一层。

## 安装依赖

```bash
python -m pip install -r requirements.txt
```

## 怎么填地址与 token

复制 `mcp_config.local.example.json` 为 `mcp_config.local.json`，替换其中的：

- `{{{{PYTHON_EXECUTABLE}}}}`：本机 Python 可执行文件路径；
- `{{{{ITERA_ROOT}}}}`：本包所在目录；
- `{{{{ITERA_HOST}}}}`：itera 服务地址；
- `{{{{AGENT_CLIENT_ID}}}}.{{{{AGENT_SECRET}}}}`：该 Agent 的完整 token。

`mcp_config.example.json` 是远程模式模板（推荐），本地模式请用 local 版本。

## 怎么在客户端里引用

把 `mcp_config.local.json` 里的 `mcpServers.itera` 合并进 MCP 客户端配置，重启客户端即可。

## 升级

本地脚本需自行分发与升级。服务端升级后请重新下载本包，并核对包名中的版本号与上方 `server.py` 校验值。
"""


@lru_cache(maxsize=1)
def _local_package() -> dict:
    """内存中生成与仓库同源的本地适配器压缩包，版本与校验值按实际文件计算。"""
    version = _adapter_version()
    server_bytes = MCP_SERVER_FILE.read_bytes()
    server_sha256 = _sha256(server_bytes)
    files = {
        "server.py": server_bytes,
        "requirements.txt": MCP_REQUIREMENTS_FILE.read_bytes(),
        "mcp_config.example.json": MCP_TEMPLATE_FILE.read_bytes(),
        "mcp_config.local.example.json": MCP_LOCAL_TEMPLATE_FILE.read_bytes(),
        "README.md": _local_readme(version, server_sha256).encode("utf-8"),
    }
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, blob in files.items():
            info = zipfile.ZipInfo(name, date_time=(2026, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = 0o644 << 16
            archive.writestr(info, blob)
    data = buffer.getvalue()
    return {
        "version": version,
        "server_sha256": server_sha256,
        "package_sha256": _sha256(data),
        "package_bytes": data,
        "package_filename": f"itera-mcp-adapter-{version}.zip",
        "files": list(files),
    }


def _guide_markdown() -> str:
    """把版本与校验值注入指南，页面与下载使用同一份渲染结果。"""
    package = _local_package()
    text = AGENT_GUIDE_FILE.read_text(encoding="utf-8")
    for key, value in {
        "{{MCP_ADAPTER_VERSION}}": package["version"],
        "{{MCP_ADAPTER_SERVER_SHA256}}": package["server_sha256"],
        "{{MCP_ADAPTER_PACKAGE}}": package["package_filename"],
        "{{MCP_ADAPTER_PACKAGE_SHA256}}": package["package_sha256"],
    }.items():
        text = text.replace(key, value)
    return text


@router.get("/api/agent-guide")
def agent_guide():
    """Agent 接入指南正文；页面渲染与下载共用同一份 Markdown。"""
    if not AGENT_GUIDE_FILE.exists():
        raise ApiError("GUIDE_NOT_FOUND", "接入指南文件缺失", 404)
    package = _local_package()
    return _ok({
        "markdown": _guide_markdown(),
        "filename": AGENT_GUIDE_FILE.name,
        "download_path": f"/docs/{AGENT_GUIDE_FILE.name}",
        "mcp_template_path": f"/docs/{MCP_TEMPLATE_FILE.name}",
        "mcp_template_filename": MCP_TEMPLATE_FILE.name,
        "remote": {
            "endpoint_path": "/mcp",
            "transport": "streamable-http",
            "template_path": f"/docs/{MCP_TEMPLATE_FILE.name}",
            "template_filename": MCP_TEMPLATE_FILE.name,
        },
        "local": {
            "version": package["version"],
            "server_sha256": package["server_sha256"],
            "server_download_path": "/docs/mcp-adapter/server.py",
            "server_filename": "server.py",
            "package_path": "/docs/mcp-adapter.zip",
            "package_filename": package["package_filename"],
            "package_sha256": package["package_sha256"],
            "files": package["files"],
        },
    })


@router.get("/docs/agent-onboarding.md")
def download_agent_guide():
    if not AGENT_GUIDE_FILE.exists():
        raise ApiError("GUIDE_NOT_FOUND", "接入指南文件缺失", 404)
    return Response(
        _guide_markdown(),
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="agent-onboarding.md"'},
    )


@router.get("/docs/mcp_config.example.json")
def download_mcp_template():
    """通用 MCP 配置模板（远程模式），任何成员可下载。"""
    if not MCP_TEMPLATE_FILE.exists():
        raise ApiError("TEMPLATE_NOT_FOUND", "MCP 配置模板缺失", 404)
    return FileResponse(MCP_TEMPLATE_FILE, media_type="application/json; charset=utf-8",
                        filename="mcp_config.example.json")


@router.get("/docs/mcp_config.local.example.json")
def download_mcp_local_template():
    """本地 stdio 模式配置模板。"""
    if not MCP_LOCAL_TEMPLATE_FILE.exists():
        raise ApiError("TEMPLATE_NOT_FOUND", "本地 MCP 配置模板缺失", 404)
    return FileResponse(MCP_LOCAL_TEMPLATE_FILE, media_type="application/json; charset=utf-8",
                        filename="mcp_config.local.example.json")


@router.get("/docs/mcp-adapter/server.py")
def download_mcp_server():
    """单文件下载本地适配层脚本。"""
    if not MCP_SERVER_FILE.exists():
        raise ApiError("SERVER_NOT_FOUND", "MCP 本地适配器缺失", 404)
    return FileResponse(MCP_SERVER_FILE, media_type="text/x-python; charset=utf-8", filename="server.py")


@router.get("/docs/mcp-adapter.zip")
def download_mcp_package():
    """本地适配器打包下载：脚本、依赖清单、配置模板与部署说明。"""
    package = _local_package()
    return Response(
        package["package_bytes"],
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{package["package_filename"]}"'},
    )


def _ok(data):
    return {"ok": True, "data": data}


@router.get("/f/{project_key}")
@router.get("/feedback/{project_key}")
def public_feedback_page(project_key: str, conn: sqlite3.Connection = Depends(get_db)):
    project = conn.execute("SELECT * FROM projects WHERE project_key = ?", (project_key,)).fetchone()
    if not project:
        raise ApiError("PROJECT_NOT_FOUND", "反馈入口不存在", 404)
    return FileResponse(FRONTEND_DIR / "public-feedback.html")


@router.get("/api/public/projects/{project_key}")
def public_project(project_key: str, conn: sqlite3.Connection = Depends(get_db)):
    project = conn.execute("SELECT * FROM projects WHERE project_key = ?", (project_key,)).fetchone()
    if not project:
        raise ApiError("PROJECT_NOT_FOUND", "反馈入口不存在", 404)
    return _ok({"project_key": project["project_key"], "name": project["name"]})


def _save_screenshots(feedback_no: str, files: list[dict], project_id: int,
                      conn: sqlite3.Connection) -> list[str]:
    """公开反馈的截图随提交动作落库，不开放单独的列表浏览。"""
    if not isinstance(files, list):
        return []
    if len(files) > MAX_IMAGES_PER_OWNER:
        raise ApiError("TOO_MANY_IMAGES", f"截图最多 {MAX_IMAGES_PER_OWNER} 张", 400)
    saved: list[str] = []
    for entry in files:
        if not isinstance(entry, dict):
            continue
        image = image_service.add_image(
            conn, project_id, "feedback", feedback_no,
            str(entry.get("filename") or ""), str(entry.get("content_base64") or ""),
        )
        saved.append(image["original_url"])
    return saved


@router.post("/api/public/f/{project_key}")
@router.post("/api/public/feedback/{project_key}")
async def submit_feedback(project_key: str, request: Request, conn: sqlite3.Connection = Depends(get_db)):
    project = conn.execute("SELECT * FROM projects WHERE project_key = ?", (project_key,)).fetchone()
    if not project:
        raise ApiError("PROJECT_NOT_FOUND", "反馈入口不存在", 404)
    raw = await request.body()
    if project["feedback_secret"]:
        signature = request.headers.get("X-Feedback-Signature", "")
        expected = hmac.new(project["feedback_secret"].encode(), raw, hashlib.sha256).hexdigest()
        if not hmac.compare_digest(signature, expected):
            raise ApiError("SIGNATURE_INVALID", "反馈签名校验失败", 401)
    import json
    try:
        payload = json.loads(raw or b"{}")
    except ValueError as exc:
        raise ApiError("INVALID_JSON", "请求体不是合法 JSON", 400) from exc

    title = str(payload.get("title") or "").strip()
    description = str(payload.get("description") or "").strip()
    if not title or not description:
        raise ApiError("MISSING_FIELDS", "标题与描述必填", 400)
    fingerprint = hashlib.sha256(f"{title}\n{description}".encode()).hexdigest()
    cutoff = (datetime.now(timezone.utc) - timedelta(minutes=10)).isoformat(timespec="seconds")
    duplicate = conn.execute(
        "SELECT * FROM feedbacks WHERE project_id = ? AND fingerprint = ? AND created_at >= ? "
        "ORDER BY id DESC LIMIT 1",
        (project["id"], fingerprint, cutoff),
    ).fetchone()
    if duplicate:
        data = feedback_row(conn, duplicate, with_evaluations=False)
        data["deduplicated"] = True
        return _ok(data)

    feedback = pools.create_feedback(conn, project, payload, source="PUBLIC", fingerprint=fingerprint)
    screenshots = _save_screenshots(feedback["feedback_no"],
                                    payload.get("screenshots") or [], project["id"], conn)
    if screenshots:
        conn.execute("UPDATE feedbacks SET screenshots = ?, updated_at = ? WHERE id = ?",
                     (dump_json(screenshots), utcnow(), feedback["id"]))
    data = feedback_row(conn, get_feedback(conn, project["id"], feedback["feedback_no"]),
                        with_evaluations=False)
    data["deduplicated"] = False
    return _ok(data)
