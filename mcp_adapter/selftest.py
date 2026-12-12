"""MCP 适配层自测：启动 stdio 服务端，列出二十个工具并调用 C3 LIST 与 C7。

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
    "c1_pool_evaluate",
    "c2_iteration_create",
    "c3_iteration_execute",
    "c4_iteration_item_submit",
    "c5_iteration_progress_update",
    "c6_memory_propose",
    "c7_usage_guide",
    "c8_feedback_list",
    "c9_workitem_list",
    "c10_feedback_submit",
    "c11_workitem_submit",
    "c12_content_update",
    "c13_notification_list",
    "c14_iteration_design_check",
    "c15_iteration_goal_update",
    "c16_feedback_promote",
    "c17_workitem_lifecycle",
    "c18_iteration_item_remove",
    "c19_iteration_release_version_fix",
    "c20_image_upload",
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
            result = await session.call_tool("c3_iteration_execute", {"action": "LIST"})
            text = "".join(getattr(item, "text", "") for item in result.content)
            print("C3 LIST 返回:", text[:500])
            payload = json.loads(text)
            print("活跃迭代数:", len(payload.get("data", {}).get("items", [])))
            result = await session.call_tool("c7_usage_guide", {})
            text = "".join(getattr(item, "text", "") for item in result.content)
            print("C7 返回:", text[:500])
            c7_payload = json.loads(text)
            print("可用工具数:", c7_payload.get("data", {}).get("environment", {}).get("available_tools"))
            print("MCP 适配层自测通过。")


if __name__ == "__main__":
    asyncio.run(main())
