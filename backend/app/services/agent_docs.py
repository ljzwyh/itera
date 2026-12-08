"""Agent 文档同源渲染：接入教程、使用教程、故障排查。

页面展示、Markdown 下载与 C8 使用教程命令都从这里取正文与版本，
避免三处内容各自维护导致漂移。
"""

from __future__ import annotations

import hashlib
import io
import re
import zipfile
from functools import lru_cache

from ..config import AGENT_DOC_VERSION, DOCS_DIR, REPO_ROOT

MCP_ADAPTER_DIR = REPO_ROOT / "mcp_adapter"
MCP_SERVER_FILE = MCP_ADAPTER_DIR / "server.py"
MCP_REQUIREMENTS_FILE = MCP_ADAPTER_DIR / "requirements.txt"
MCP_TEMPLATE_FILE = MCP_ADAPTER_DIR / "mcp_config.example.json"
MCP_LOCAL_TEMPLATE_FILE = MCP_ADAPTER_DIR / "mcp_config.local.example.json"

AGENT_DOCS = (
    {
        "id": "onboarding",
        "filename": "agent-onboarding.md",
        "title": "接入教程",
        "subtitle": "凭证获取、客户端配置与连通性验证",
    },
    {
        "id": "usage",
        "filename": "agent-usage.md",
        "title": "使用教程",
        "subtitle": "C1–C19 命令、完整研发流程与图片取用",
    },
    {
        "id": "troubleshooting",
        "filename": "agent-troubleshooting.md",
        "title": "故障排查",
        "subtitle": "接入失败自查与拒绝码按场景归类",
    },
    {
        "id": "commands",
        "filename": "agent-commands.md",
        "title": "命令清单",
        "subtitle": "C1–C19 命令速查、权限与开关口径",
    },
)

# 使用手册页面只展示三份讲解型文档；命令清单作为独立子页单独提供。
GUIDE_PAGE_IDS = ("onboarding", "usage", "troubleshooting")


def _sha256(blob: bytes) -> str:
    return hashlib.sha256(blob).hexdigest()


def adapter_version() -> str:
    match = re.search(r'^__version__\s*=\s*"([^"]+)"', MCP_SERVER_FILE.read_text(encoding="utf-8"), re.M)
    return match.group(1) if match else "0.0.0"


def _local_readme(version: str, server_sha256: str) -> str:
    return f"""# itera MCP 本地适配器 v{version}

- `server.py` sha256：`{server_sha256}`
- 适用场景：离线环境，或需要自行修改协议适配层。
- 推荐做法：优先使用云端接入（客户端只填地址与 token，无需分发本包）。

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

`mcp_config.example.json` 是云端接入模板（推荐），本地接入请用 local 版本。

## 怎么在客户端里引用

把 `mcp_config.local.json` 里的 `mcpServers.itera` 合并进 MCP 客户端配置，重启客户端即可。

## 升级

本地脚本需自行分发与升级。服务端升级后请重新下载本包，并核对包名中的版本号与上方 `server.py` 校验值。
"""


@lru_cache(maxsize=1)
def local_package() -> dict:
    """内存中生成与仓库同源的本地适配器压缩包，版本与校验值按实际文件计算。"""
    version = adapter_version()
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


def render_doc(doc_id: str) -> str:
    """把版本与校验值注入文档，页面、下载与 C8 共用同一份渲染结果。"""
    meta = next((entry for entry in AGENT_DOCS if entry["id"] == doc_id), None)
    if meta is None:
        raise KeyError(doc_id)
    package = local_package()
    text = (DOCS_DIR / meta["filename"]).read_text(encoding="utf-8")
    for key, value in {
        "{{MCP_ADAPTER_VERSION}}": package["version"],
        "{{MCP_ADAPTER_SERVER_SHA256}}": package["server_sha256"],
        "{{MCP_ADAPTER_PACKAGE}}": package["package_filename"],
        "{{MCP_ADAPTER_PACKAGE_SHA256}}": package["package_sha256"],
        "{{AGENT_DOC_VERSION}}": AGENT_DOC_VERSION,
    }.items():
        text = text.replace(key, value)
    return text


def doc_page(doc_id: str, with_markdown: bool = True) -> dict:
    meta = next(entry for entry in AGENT_DOCS if entry["id"] == doc_id)
    page = {
        "id": meta["id"],
        "title": meta["title"],
        "subtitle": meta["subtitle"],
        "filename": meta["filename"],
        "download_path": f"/docs/{meta['filename']}",
    }
    if with_markdown:
        page["markdown"] = render_doc(doc_id)
    return page


def all_pages() -> list[dict]:
    """使用手册三页；命令清单独立成页，由 command_page() 提供。"""
    return [doc_page(doc_id) for doc_id in GUIDE_PAGE_IDS]


def command_page(with_markdown: bool = True) -> dict:
    return doc_page("commands", with_markdown=with_markdown)


def select_sections(markdown: str, keywords: tuple[str, ...]) -> str:
    """按二级标题筛选章节；不传关键词时返回全文。"""
    if not keywords:
        return markdown
    blocks = re.split(r"(?m)^(?=## )", markdown)
    head, sections = blocks[0], blocks[1:]
    picked = [block for block in sections if any(key in block.splitlines()[0] for key in keywords)]
    return (head + "".join(picked)).strip() + "\n"
