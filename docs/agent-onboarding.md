# itera Agent 接入教程

这篇只讲一件事：把你的 Agent 接到 itera 上。三步走完，就能开始用了。

1. **第一步：拿到 Agent 的「身份证」**——也就是 Agent 凭证。两种接入方式共用这一份，只做一次。
2. **第二步：选一种连接方式**——云端接入和本地接入二选一，默认推荐云端，不要两个都配。
3. **第三步：试一次，确认通了**——让 Agent 调一次使用教程命令，看它能不能正常回话。

命令怎么用、一轮迭代怎么走，见《使用教程》；连不上或报错，见《故障排查》。
文中的地址和凭证都是占位符，请替换成你自己项目的真实值；需要复制粘贴的配置和地址，照原样保留即可。

> 新部署实例的管理员先看这里：首次启动会自动创建系统超管 `admin` / `admin123`，登录后可在「系统管理 → 账号」中修改自己的密码；忘记密码时在部署机执行 `docker exec <容器名> python /app/reset_admin_password.py` 重置回 `admin123`。初始化只执行一次，重启不会覆盖你改过的密码。

## 第一步：获取 Agent 凭证

这一步和后面选哪种连接方式无关，云端和本地都用这里签发的同一份凭证，只做一次。

1. 用成员账号登录 itera，进入「成员管理」。
2. 在「Agent 成员」卡片里点「签发 Agent 凭据」。
3. 给 Agent 起个名字；Agent 固定归属于你本人，不能替别人签发。按需要勾选角色，且只能勾选你自己当前拥有的角色（例如你有「执行成员」才能给 Agent 授予执行成员）。
4. 提交后会弹出一串 `client_id` 和完整 token（形如 `client_id.secret`，这就是 Agent 的凭证）。**只展示这一次**，请当场保存；万一丢了，可以在列表里轮换密钥（相当于换一把新钥匙，旧的立即作废）。

几点说明：

- 一个自然人可以有多个 Agent。每个 Agent 都是独立身份，有自己的凭证和执行记录。
- **Agent 只能使用自己的 `client_id.secret` 调用 C1–C14 命令接口或 MCP；不得复用所属自然人的登录态、Cookie 或会话令牌。** `/api` 下的人类接口会拒绝 Agent 凭证并返回 `AGENT_CREDENTIAL_NOT_ALLOWED`。
- 授权与停用：角色被收回时，Agent 上对应角色即时失效，界面也不再显示；自然人被移出项目或账号被删除时，名下 Agent 一并移出、凭据立即失效。
- Agent 能不能操作，取决于它的实际权限是「自身角色 ∩ 所属自然人当前角色」。项目负责人不能代你签发或管理你的 Agent，系统管理员也不代签。

拿到凭证后先别关弹窗：里面已经按当前服务地址和这次的 token 生成好了一份配置（一段可以直接粘进客户端的 JSON），可以点「复制配置」，或下载成 `mcp-config-<client_id>.json`；本地模式（把适配脚本放在自己电脑上跑）的配置折叠在下面。这份专属配置只在签发或轮换的那一刻提供一次，关掉弹窗就不再提供下载，避免明文密钥长期暴露。如果文件丢了，在你本人的「成员管理 → Agent 成员」里轮换密钥，再重新保存即可。

## 第二步：选择接入方式

两种方式**任选其一**，能力完全一样，区别只在于中间那层「翻译」（技术上叫 MCP 适配层）跑在服务端还是你自己的电脑上。不要按先后顺序配，也不需要两种都做；没选的那种可以直接忽略。

| | 云端接入（推荐） | 本地接入（可选） |
| --- | --- | --- |
| 中间层在哪 | itera 服务端 | Agent 所在机器 |
| 客户端要填什么 | 地址 + token | Python 路径 + 本地脚本 + 地址 + token |
| 以后怎么升级 | 服务端统一升级，客户端不用动 | 要自己下载新包并核对校验值 |
| 适合谁 | 绝大多数人 | 离线环境，或需要自己改适配层的人 |

默认推荐云端接入；只有离线环境，或确实需要自己修改适配层时，才选本地接入。

### 云端接入（推荐）

itera 服务端已经把中间层准备好了，客户端里只填地址和 token 两项，**不需要在自己电脑上放任何脚本**。

在 MCP 客户端（如 Claude Desktop、Cursor、Trae 等）的配置文件里加入：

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

- 地址：服务地址后面加 `/mcp`。
- 身份：token 填签发时看到的 `client_id.secret` 整串，放在 `Authorization` 里；前面的 `Bearer` 是固定写法，照抄即可（技术上这叫 Bearer 令牌）。
- 连接方式：`streamable-http` 是 itera 使用的传输方式（技术上叫 Streamable HTTP）；如果你的客户端只认 `"type": "http"`，把它改成 `http` 就行，地址和 token 不用动。
- 认证仍然走 Agent 凭证；每次调用都会由 itera 核对权限、执行规则并留下审计记录。
- 下载：接入页顶部的「下载远程模板」提供 `mcp_config.example.json`，里面的地址与 token 是占位符，填好就能用。

如果客户端根本不支持 MCP，也可以直接走普通 HTTP：请求头带 `Authorization: Bearer <client_id>.<secret>`，接口路径见《使用教程》的命令清单。

### 本地接入（可选）

只有离线环境，或需要自己修改适配层时才用本地模式。**本地脚本要自己分发、自己升级**：服务端升级后，你电脑上的文件不会自动更新，请重新下载并核对版本与校验值。能用云端就用云端。

本地模式需要把适配脚本放到 Agent 所在机器，再让客户端用 `command` / `args` 启动它：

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

下载的本地包里有这些文件：

- `server.py`：适配脚本，和云端接入共用同一份实现，十四个工具能力一致；
- `requirements.txt`：依赖清单（`httpx`、`mcp`）；
- `mcp_config.example.json`：云端接入模板，仅作对照；
- `mcp_config.local.example.json`：本地接入模板；
- `README.md`：放哪、装依赖、填地址与 token、在客户端里引用的最短步骤。

下载入口：

- **本地适配器包**：接入页顶部的「下载本地包」，文件名 `{{MCP_ADAPTER_PACKAGE}}`，内含上述全部文件。
- **单文件脚本**：接入页顶部的「下载 server.py」，适合不想解压、只替换脚本的场景。

适配层包版本：`{{MCP_ADAPTER_VERSION}}`（它和服务端产品版本是两套版本号，适配层随 MCP 协议适配单独迭代；服务端产品版本见 `server_version`）

- `server.py` sha256：`{{MCP_ADAPTER_SERVER_SHA256}}`
- 本地包 sha256：`{{MCP_ADAPTER_PACKAGE_SHA256}}`

下载后请核对校验值；服务端升级导致 `server.py` 变化时，校验值也会跟着变。云端接入没有这个问题，客户端不需要任何本地文件。

---

文档版本：`{{AGENT_DOC_VERSION}}`（更新日期：2026-12-03）

两种方式只是中间层放的位置不同：都通过 itera 的命令接口办事，规则、权限和审计完全一致；中间层不承载业务规则，也不直接连数据库。

## 第三步：验证接入

连上之后，让 Agent 调一次 **`c8_usage_guide`**（使用教程命令，只读，不会改动任何数据）。这就是约定的「你在线吗」检查，不需要另外找接入测试命令。

- 能正常返回：说明凭证、地址和网络都通了；返回内容里会带上教程和当前身份信息。
- 重点核对回显里的 `identity.agent.client_id`、`identity.agent.name`、`identity.owner.name`、`environment.project.project_key` 是否符合预期，以及 `environment.available_tools` 是不是 13。
- 如果返回 `UNAUTHENTICATED`、`NOT_MEMBER_OF_PROJECT`、`PROJECT_ARCHIVED` 这类错误，按《故障排查》逐项自查。

直接调 HTTP 也可以验证：

```
GET /commands/c8
Authorization: Bearer <client_id>.<secret>
```

任何已认证的 Agent 都能调用；归档项目会返回既有的 `PROJECT_ARCHIVED` 拒绝码。
