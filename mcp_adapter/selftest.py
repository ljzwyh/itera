"""MCP 适配层自测：启动 stdio 服务端，列出十三个工具并调用 C4 LIST 与 C8。

用法：python mcp_adapter/selftest.py
需要后端已启动；Agent token 可用环境变量 ITERA_AGENT_TOKEN 覆盖。
"""

from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

SERVER = Path(__file__).with_name("server.py")
EXPECTED = {
    "c1_feedback_evaluate",
    "c2_workitem_evaluate",
    "c3_iteration_create",
    "c4_iteration_execute",
    "c5_iteration_item_submit",
    "c6_iteration_progress_update",
    "c7_memory_propose",
    "c8_usage_guide",
    "c9_feedback_list",
    "c10_workitem_list",
    "c11_feedback_submit",
    "c12_workitem_submit",
    "c13_content_update",
}


async def main() -> None:
    env = {
        **os.environ,
        "ITERA_SERVER_URL": os.environ.get("ITERA_SERVER_URL", "http://127.0.0.1:8000"),
        "ITERA_AGENT_TOKEN": os.environ.get("ITERA_AGENT_TOKEN", "agt_demo001.itera-demo-secret"),
    }
    params = StdioServerParameters(command=sys.executable, args=[str(SERVER)], env=env)
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = await session.list_tools()
            names = {tool.name for tool in tools.tools}
            print("工具:", ", ".join(sorted(names)))
            missing = EXPECTED - names
            if missing:
                raise SystemExit(f"缺少工具: {sorted(missing)}")
            result = await session.call_tool("c4_iteration_execute", {"action": "LIST"})
            text = "".join(getattr(item, "text", "") for item in result.content)
            print("C4 LIST 返回:", text[:500])
            payload = json.loads(text)
            print("未闭环迭代数:", len(payload.get("data", {}).get("items", [])))
            result = await session.call_tool("c8_usage_guide", {})
            text = "".join(getattr(item, "text", "") for item in result.content)
            print("C8 返回:", text[:500])
            c8_payload = json.loads(text)
            print("可用工具数:", c8_payload.get("data", {}).get("environment", {}).get("available_tools"))
            print("MCP 适配层自测通过。")


if __name__ == "__main__":
    asyncio.run(main())
