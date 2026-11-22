# itera Agent 接入教程

这份教程只讲一件事：把 Agent 连到 itera。按三步走完，就能开始调用命令。

1. **第一步：获取 Agent 凭证**——两种接入方式共用同一份凭证，只需做一次。
2. **第二步：选择接入方式**——云端接入与本地接入任选其一，不要同时配置。
3. **第三步：验证接入**——调用一次 `c8_usage_guide`，确认凭证、端点与网络都通了。

命令怎么用、典型流程怎么串，见《使用教程》；报错与拒绝码，见《故障排查》。
文中所有地址与凭证都是占位符，请替换成你自己项目的真实值。

## 第一步：获取 Agent 凭证

这一步与接入方式无关，云端接入和本地接入都使用这里签发的同一份凭证，只做一次即可。

1. 用成员账号登录 itera，进入「成员与设置」。
2. 在「Agent 成员」卡片点击「签发 Agent 凭据」。
3. 填写 Agent 名称、选择所属负责人（自然人），按需要勾选「执行成员」等角色。
4. 提交后会弹出 `client_id` 与完整 token（格式为 `client_id.secret`）。**只展示这一次**，请立即保存；遗失可在列表里轮换密钥。

要点：

- 一个自然人负责人可以绑定多个 Agent，每个 Agent 都是独立身份，有独立凭证与独立执行记录。
- 同一负责人名下的 Agent 不能互相顶替凭证，也不会因为同属一人而共享「执行主理」身份。
- 能否操作仍按负责人是否为本项目成员判定；请先用负责人账号把 Agent 绑定到项目里。

拿到凭证后先不要关闭弹窗：弹窗内已按当前服务地址与本次 token 生成完整的 `mcpServers` 配置，可直接「复制配置」，或下载为 `mcp-config-<client_id>.json`；本地 stdio 形态在弹窗内折叠展示。专属配置只在签发或轮换的那一刻提供一次，关闭弹窗后不再提供下载，避免明文密钥长期暴露。如果文件丢了，让管理员在「Agent 成员」里轮换密钥，再重新保存即可。

## 第二步：选择接入方式

两种方式**任选其一**，能力完全一致，区别只在协议适配层跑在哪里。不要按先后顺序配置，也不需要两种都做；未选中的方式可以完全忽略。

| | 云端接入（推荐） | 本地接入（可选） |
| --- | --- | --- |
| 适配层位置 | itera 服务端 | Agent 所在机器 |
| 客户端需要填 | 地址 + token | Python 路径 + 本地脚本 + 地址 + token |
| 升级维护 | 服务端统一升级，客户端不用改 | 需自行下载新包并核对校验值 |
| 适合场景 | 绝大多数接入 | 离线环境，或需要自行修改协议层 |

默认推荐云端接入；只有离线环境或确实需要自行修改协议层时，才选本地接入。

### 云端接入（推荐）

itera 服务端直接提供 MCP 端点，客户端只需要地址与 token 两项，**不需要在成员机器上放任何脚本**。

在 MCP 客户端（如 Claude Desktop、Cursor、Trae 等）的配置文件中加入：

```json
{
  "mcpServers": {
    "itera": {
      "type": "streamable-http",
      "url": "http://{{ITERA_HOST}}:8000/mcp",
      "headers": {
        "Authorization": "Bearer {{AGENT_CLIENT_ID}}.{{AGENT_SECRET}}"
      }
    }
  }
}
```

- 端点：`/mcp`，传输方式：Streamable HTTP。
- `url` 填服务地址加 `/mcp`；token 填签发时看到的 `client_id.secret` 整串，放在 `Authorization: Bearer` 里。
- 如果客户端只认 `"type": "http"`，把值改成 `http` 即可，地址与 token 两项不变。
- 认证沿用 Agent 凭证；每次工具调用仍由 itera 内核鉴权、执行规则并写审计。
- 下载：接入页顶部的「下载远程模板」提供 `mcp_config.example.json`，地址与 token 是占位符，填好即可用。

如果客户端不支持 MCP，也可以直接调用 HTTP：请求头带 `Authorization: Bearer <client_id>.<secret>`，接口路径见《使用教程》的命令清单。

### 本地接入（可选）

只有离线环境，或需要自行修改协议适配层时才用本地模式。**本地脚本需要自行分发与升级**：服务端升级后，本地文件不会自动更新，请重新下载并核对版本与校验值。能用云端接入时优先用云端。

本地模式需要把适配器放到 Agent 所在机器，并通过 `command`/`args` 启动：

```json
{
  "mcpServers": {
    "itera": {
      "command": "{{PYTHON_EXECUTABLE}}",
      "args": ["{{ITERA_ROOT}}/mcp_adapter/server.py"],
      "env": {
        "ITERA_SERVER_URL": "http://{{ITERA_HOST}}:8000",
        "ITERA_AGENT_TOKEN": "{{AGENT_CLIENT_ID}}.{{AGENT_SECRET}}"
      }
    }
  }
}
```

本地包下载后包含：

- `server.py`：适配层脚本，十二个工具与云端接入共用同一份实现；
- `requirements.txt`：依赖清单（`httpx`、`mcp`）；
- `mcp_config.example.json`：云端接入模板，仅作对照；
- `mcp_config.local.example.json`：本地接入模板；
- `README.md`：放哪、装依赖、填地址与 token、在客户端里引用的最短步骤。

下载入口：

- **本地适配器包**：接入页顶部的「下载本地包」，文件名 `{{MCP_ADAPTER_PACKAGE}}`，内含上述全部文件。
- **单文件脚本**：接入页顶部的「下载 server.py」，适合不想解压、只替换脚本的场景。

适配层包版本：`{{MCP_ADAPTER_VERSION}}`（独立于服务端产品版本，随 MCP 协议适配迭代；服务端产品版本见 `server_version`）

- `server.py` sha256：`{{MCP_ADAPTER_SERVER_SHA256}}`
- 本地包 sha256：`{{MCP_ADAPTER_PACKAGE_SHA256}}`

下载后请核对校验值；服务端升级导致 `server.py` 变化时，校验值会随之改变。云端接入没有这个问题，客户端不需要任何本地文件。

两种方式只是传输位置不同：都通过 itera 的命令接口执行业务，规则、权限与审计完全一致；MCP 层不承载业务规则，也不直连数据库。

## 第三步：验证接入

连上后调用一次 **`c8_usage_guide`**（使用教程命令，只读、无副作用）。它是约定的连通性验证方式，不再单设独立的「接入测试」命令。

- 调用成功：说明凭证、端点、网络都通了，返回体会同时带回教程内容与身份环境回显。
- 重点核对回显里的 `identity.agent.client_id`、`identity.agent.name`、`identity.owner.name`、`environment.project.project_key` 是否与预期一致，以及 `environment.available_tools` 是否为 8。
- 如果返回 `UNAUTHENTICATED`、`NOT_MEMBER_OF_PROJECT`、`PROJECT_ARCHIVED` 等错误，按《故障排查》逐项自查。

直接调用 HTTP 也可以验证：

```
GET /commands/c8
Authorization: Bearer <client_id>.<secret>
```

任何已认证的 Agent 都可以调用；归档项目会返回既有的 `PROJECT_ARCHIVED` 拒绝码。
