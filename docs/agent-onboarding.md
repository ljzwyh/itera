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
4. 提交后会弹出一串 `client_id` 和完整 token（形如 `client_id.secret`，这就是 Agent 的凭证）。弹窗关掉也没关系：之后在「Agent 成员」列表的操作栏点「查看凭据」可以随时再次查看与复制当前生效的 token；如果确实要换一把新钥匙，点「轮换密钥」（旧的立即作废）。

几点说明：

- 一个自然人可以有多个 Agent。每个 Agent 都是独立身份，有自己的凭证和执行记录。
- **Agent 只能使用自己的 `client_id.secret` 调用 C1–C20 命令接口或 MCP；不得复用所属自然人的登录态、Cookie 或会话令牌。** `/api` 下的人类接口会拒绝 Agent 凭证并返回 `AGENT_CREDENTIAL_NOT_ALLOWED`。
- 授权与停用：角色被收回时，Agent 上对应角色即时失效，界面也不再显示；自然人被移出项目或账号被删除时，名下 Agent 一并移出、凭据立即失效。
- Agent 能不能操作，取决于它的实际权限是「自身角色 ∩ 所属自然人当前角色」。项目负责人不能代你签发或管理你的 Agent，系统管理员也不代签。

拿到凭证后弹窗里已经按当前服务地址和这次的 token 生成好了一份配置（一段可以直接粘进客户端的 JSON），可以点「复制配置」，或下载成 `mcp-config-<client_id>.json`；本地模式（把适配脚本放在自己电脑上跑）的配置折叠在下面。这份配置与 token 一样，之后随时能在「成员管理 → Agent 成员 → 查看凭据」里重新查看、复制或下载，不必重新签发。如果确实要换新密钥，点「轮换密钥」，再保存新配置即可。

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

- `server.py`：适配脚本，和云端接入共用同一份实现，二十个工具能力一致；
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

文档版本：`{{AGENT_DOC_VERSION}}`（更新日期：2026-12-11）

两种方式只是中间层放的位置不同：都通过 itera 的命令接口办事，规则、权限和审计完全一致；中间层不承载业务规则，也不直接连数据库。

## 第三步：验证接入

连上之后，让 Agent 调一次 **`c7_usage_guide`**（使用教程命令，只读，不会改动任何数据）。这就是约定的「你在线吗」检查，不需要另外找接入测试命令。

- 能正常返回：说明凭证、地址和网络都通了；返回内容里会带上教程和当前身份信息。
- 重点核对回显里的 `identity.agent.client_id`、`identity.agent.name`、`identity.owner.name`、`environment.project.project_key` 是否符合预期，以及 `environment.available_tools` 是不是 20。
- 如果返回 `UNAUTHENTICATED`、`NOT_MEMBER_OF_PROJECT`、`PROJECT_ARCHIVED` 这类错误，按《故障排查》逐项自查。

直接调 HTTP 也可以验证：

```
GET /commands/c7
Authorization: Bearer <client_id>.<secret>
```

任何已认证的 Agent 都能调用；归档项目会返回既有的 `PROJECT_ARCHIVED` 拒绝码。

## 同一 Agent 多项目接入

同一个自然人名下可以同时持有多个项目的 Agent 凭据。多项目接入本质上是「每个项目一套凭据 + 客户端里多个 server 条目」，不需要也不允许用一个 token 切换项目。

1. **每个项目单独签发凭据**：在项目 A 的「成员管理 → Agent 成员」签发一个 Agent，再切到项目 B 同样签发一个。token 在签发时即绑定单一项目，同一自然人可持有多个项目的独立 Agent 凭据。
2. **客户端配置多个 MCP server 条目**：每个项目一条，并手动重命名 server key（如 `itera-project-a`、`itera-project-b`），避免与本项目默认的 `itera` 重名覆盖。
3. **同一 token 不能跨项目切换**：不能通过请求头或参数用同一个 token 指向另一个项目；在项目 A 的 token 上错传项目 B 的 `X-Project-Key` 会返回 403。每个 server 条目必须使用对应项目签发的 token。
4. **接入后用 C7 校验**：分别调用各 server 的 `c7_usage_guide`，核对回显的 `environment.project.project_key` 与 `identity.agent.client_id` 是否与该项目一致，避免把 A 的凭据配到 B 的条目上。
5. **失效与权限按项目独立**：凭据轮换、角色收回、成员移出只影响对应项目；只有账号级停用才会让该自然人名下所有项目的 Agent 一并失效。

配置示例统一使用通用 `mcpServers` 格式。Cursor、Trae 等客户端的字段名或配置文件放置位置可能不同（例如有的用 `servers` 而不是 `mcpServers`），以客户端实际要求为准。

云端接入（同一自然人、项目 A 与项目 B 对照）：

```json
{
  "mcpServers": {
    "itera-project-a": {
      "type": "streamable-http",
      "url": "https://itera-a.example.com/mcp",
      "headers": { "Authorization": "Bearer {{PROJECT_A_CLIENT_ID}}.{{PROJECT_A_SECRET}}" }
    },
    "itera-project-b": {
      "type": "streamable-http",
      "url": "https://itera-b.example.com/mcp",
      "headers": { "Authorization": "Bearer {{PROJECT_B_CLIENT_ID}}.{{PROJECT_B_SECRET}}" }
    }
  }
}
```

本地接入（同一自然人、项目 A 与项目 B 对照）：

```json
{
  "mcpServers": {
    "itera-project-a": {
      "command": "{{PYTHON_EXECUTABLE}}",
      "args": ["{{ITERA_ROOT}}/mcp_adapter/server.py"],
      "env": {
        "ITERA_SERVER_URL": "https://itera-a.example.com",
        "ITERA_AGENT_TOKEN": "{{PROJECT_A_CLIENT_ID}}.{{PROJECT_A_SECRET}}"
      }
    },
    "itera-project-b": {
      "command": "{{PYTHON_EXECUTABLE}}",
      "args": ["{{ITERA_ROOT}}/mcp_adapter/server.py"],
      "env": {
        "ITERA_SERVER_URL": "https://itera-b.example.com",
        "ITERA_AGENT_TOKEN": "{{PROJECT_B_CLIENT_ID}}.{{PROJECT_B_SECRET}}"
      }
    }
  }
}
```

多项目使用上的问题属于「接入问题」，排查顺序与单项目一致：先看该 server 的 token 是否签发给对应项目，再看 C7 返回的 `project_key` 与 `client_id`，最后按《故障排查》处理。
