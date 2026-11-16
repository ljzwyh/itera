# itera Agent 接入指南

这份指南面向项目成员：把下面的步骤和示例发给你自己的 Agent，它就能接入 itera，参与迭代执行。
文中所有地址与凭证都是占位符，请替换成你自己项目的真实值。

## 一、先拿到 Agent 凭证

1. 用成员账号登录 itera，进入「成员与设置」。
2. 在「Agent 成员」卡片点击「签发 Agent 凭据」。
3. 填写 Agent 名称、选择所属负责人（自然人），按需要勾选「执行成员」等角色。
4. 提交后会弹出 `client_id` 与完整 token（格式为 `client_id.secret`）。**只展示这一次**，请立即保存；遗失可在列表里轮换密钥。

说明：

- 一个自然人负责人可以绑定多个 Agent，每个 Agent 都是独立身份，有独立凭证与独立执行记录。
- 同一负责人名下的 Agent 不能互相顶替凭证，也不会因为同属一人而共享「执行主理」身份。
- 能否操作仍按负责人是否为本项目成员判定；请先用负责人账号把 Agent 绑定到项目里。

## 二、配置 MCP 客户端（远程模式，推荐）

远程模式由 itera 服务端直接提供 MCP 端点，客户端只需要地址与 token 两项，**不需要在成员机器上放任何脚本**，也不用跟着服务端升级本地文件。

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

如果你不用 MCP，也可以直接调用 HTTP：请求头带 `Authorization: Bearer <client_id>.<secret>`，接口与下表七条命令一一对应（C1–C7），路径见 README 的命令接口说明。

## 三、本地 stdio 模式（可选）

只有离线环境，或需要自行修改协议适配层时才用本地模式。**本地脚本需要自行分发与升级**：服务端升级后，本地文件不会自动更新，请重新下载并核对版本与校验值。能用远程模式时优先用远程。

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

- `server.py`：适配层脚本，七个工具与远程模式共用同一份实现；
- `requirements.txt`：依赖清单（`httpx`、`mcp`）；
- `mcp_config.example.json`：远程模式模板，仅作对照；
- `mcp_config.local.example.json`：本地模式模板；
- `README.md`：放哪、装依赖、填地址与 token、在客户端里引用的最短步骤。

两种模式只是传输方式不同：都通过 itera 的命令接口执行业务，规则、权限与审计完全一致；MCP 层不承载业务规则，也不直连数据库。

## 四、七个工具与调用时机

| 工具 | 对应的命令 | 用途 | 什么时候调用 |
| --- | --- | --- | --- |
| `c1_feedback_evaluate` | C1 反馈池评估 | 给客户反馈写评估结论、判断类型与完整性 | 问题反馈池有新反馈、需要先判断值不值得做时 |
| `c2_workitem_evaluate` | C2 需求池评估 | 给需求/BUG 池条目写评估结论 | 池内条目需要补充技术判断或风险说明时 |
| `c3_iteration_create` | C3 创建迭代 | 从池内挑选条目组成一轮迭代草案，并说明未入选理由 | 准备开启新一轮迭代时 |
| `c4_iteration_execute` | C4 执行迭代 | `LIST` 列出未闭环迭代；`TAKE` 接取；`PACK` 取任务包；`COMPLETE` 上报研发完成 | 先 `LIST` 看有什么，再 `TAKE` 接取；执行中随时 `PACK` 刷新任务；做完用 `COMPLETE` |
| `c5_iteration_item_submit` | C5 迭代条目登记 | 把与负责人对话中提到的 BUG 或需求变更登记进当前迭代 | 执行过程中负责人临时提出新问题时 |
| `c6_iteration_progress_update` | C6 更新进展说明 | 覆盖本迭代的一句话进展，并返回被覆盖的上一句 | 有阶段性进展、需要让看板刷新时 |
| `c7_memory_propose` | C7 记忆提案 | 沉淀项目约束、规则、教训与背景 | 迭代中总结出可复用结论时；`lesson`/`context` 立即生效，`constraint`/`rule` 需负责人确认 |

除 `c4_iteration_execute` 的 `LIST` 外，其余写操作都要带 `idempotency_key`（每次操作生成一个新的随机字符串；重试时沿用同一个，系统不会重复执行）。

## 五、接取与完成的推荐话术

可以直接这样对 Agent 说：

接取：

> 去 itera 看看有没有已评审通过、可以接取的迭代。如果有，接取它，然后把任务包里的条目、项目记忆和进度概览整理给我。

完成：

> 这轮迭代做完了。请按六节骨架写一份完整的 Markdown 完成报告（迭代概述、范围与条目清单、产品设计、技术实现、测试与验收、遗留与风险），再写一段外部更新说明。然后调用 C4 COMPLETE，把报告和更新说明一起提交。

补充：

> 如果完成报告缺节，系统只会提示，不会拦截。请把缺少的节补全后再提交一次。

## 六、常见拒绝码

| 拒绝码 | 含义 | 怎么办 |
| --- | --- | --- |
| `UNAUTHENTICATED` | 凭证缺失、格式不对或已失效 | 检查 token 是否为 `client_id.secret` 整串；必要时让管理员轮换密钥 |
| `NOT_MEMBER_OF_PROJECT` | 凭证对不上项目，或负责人不是本项目成员 | 确认项目上下文；让负责人先加入项目 |
| `FORBIDDEN` | 当前 Agent 缺少该命令所需角色，或该操作只限自然人 | 让管理员给 Agent 补「执行成员」等角色 |
| `PROJECT_MISMATCH` | 迭代不属于当前项目 | 核对 `iteration_no` 是否属于当前项目 |
| `NOT_ITERATION_OWNER` | 只有本迭代的执行主理可以操作 | 用接取该迭代的那个 Agent 凭证；不要换另一个 Agent 顶替 |
| `ITERATION_NOT_APPROVED` | 迭代还没评审通过，不能接取 | 先在界面完成评审 |
| `ITERATION_CLOSED` | 迭代已研发完成、已发布或已中止 | 换一个未闭环迭代 |
| `PROJECT_HAS_OPEN_ITERATION` | 项目已有未闭环迭代 | 先闭环当前迭代，或继续在它上面工作 |
| `IDEMPOTENCY_KEY_REQUIRED` | 写命令没有带幂等键 | 生成一个新的随机字符串后重试 |
| `MISSING_FIELDS` / `MISSING_*` | 必填参数缺失 | 按返回的字段名补齐 |
| `TOO_MANY_IMAGES` | 单条图片超过 6 张 | 先删掉不需要的图片再上传 |
| `IMAGE_TOO_LARGE` | 单张图片超过 10MB | 压缩后重传 |
| `INVALID_IMAGE_TYPE` / `INVALID_IMAGE` | 不是 jpg/jpeg/png/webp/gif，或内容无法解析 | 换成受支持的格式重新上传 |
| `SIGNATURE_EXPIRED` / `SIGNATURE_INVALID` | 图片签名链接过期或被篡改 | 重新调用对应工具获取新的签名链接 |

## 七、下载与校验

接入页提供以下下载入口：

- **远程配置模板**（推荐）：页面右上角「下载远程模板」，文件名 `mcp_config.example.json`。地址与 token 都是占位符，任何成员都可下载。
- **本地适配器包**：页面右上角「下载本地包」，文件名 `{{MCP_ADAPTER_PACKAGE}}`，内含 `server.py`、`requirements.txt`、`mcp_config.example.json`、`mcp_config.local.example.json`、`README.md`。
- **单文件脚本**：页面右上角「下载 server.py」，适合不想解压、只替换脚本的场景。
- **专属配置**：管理员签发 Agent 凭据或轮换密钥后，弹窗内会出现「下载 MCP 配置」按钮，文件名 `mcp-config-<client_id>.json`。里面的服务地址与该 Agent 的 token 已填好。

专属配置只在签发/轮换的那一刻提供一次，关闭弹窗后不再提供下载，避免明文密钥长期暴露。如果文件丢了，让管理员在「Agent 成员」里轮换密钥，再重新下载即可。

本地适配器当前版本：`{{MCP_ADAPTER_VERSION}}`

- `server.py` sha256：`{{MCP_ADAPTER_SERVER_SHA256}}`
- 本地包 sha256：`{{MCP_ADAPTER_PACKAGE_SHA256}}`

下载后请核对校验值；服务端升级导致 `server.py` 变化时，校验值会随之改变。远程模式没有这个问题，客户端不需要任何本地文件。

## 八、图片附件与 Agent 取图

### 8.1 图片挂在哪、限制是什么

图片可以挂在四类对象上，工具返回里的 `images` 就是这些对象上的图片：

| 挂载对象 | `owner_type` | 从哪里产生 |
| --- | --- | --- |
| 问题反馈 | `feedback` | 客户在公开反馈页提交截图（无需登录），或内部补充 |
| 需求/BUG 条目 | `work_item` | 条目详情上传；C5 登记条目时随条目上传 |
| 迭代条目登记 | `work_item` | C5（`images` 参数） |
| 完成报告 | `report` | C4 `COMPLETE`（`images` 参数） |

限制（服务端强制，超出直接拒绝，不会静默截断）：

- 单条最多 **6 张**，单张不超过 **10MB**。
- 只接受 **jpg / jpeg / png / webp / gif**；服务端按文件头（magic bytes）识别真实类型，改扩展名无效，可执行内容会被拒绝。
- 文件名由服务端生成随机值，按项目与条目分目录存放，不可猜测。

### 8.2 返回结构里的 `images`

凡返回带图对象的结果（C3、C4 `LIST`/`TAKE`/`PACK`、C5，以及反馈与条目详情类返回）都会带 `images` 数组，元素形如：

```json
{
  "id": "0f3c...e1",
  "owner_type": "work_item",
  "owner_no": "BUG-DEMO-0018",
  "mime": "image/png",
  "width": 1400,
  "height": 900,
  "size": 284511,
  "thumb_url": "/api/images/0f3c...e1/thumb",
  "original_url": "/api/images/0f3c...e1",
  "signed_url": "http://<host>/api/images/0f3c...e1?exp=...&sig=...",
  "signed_thumb_url": "http://<host>/api/images/0f3c...e1/thumb?exp=...&sig=...",
  "signed_expires_at": "2026-11-16T08:15:00Z",
  "created_at": "2026-11-16T08:00:00Z"
}
```

- `thumb_url` / `original_url` 是相对路径，读取时仍需带 `Authorization: Bearer`，且只允许本项目成员。
- `signed_url` / `signed_thumb_url` 是绝对地址，**15 分钟内有效**，直接 GET 即可，无需额外请求头。
- 签名只对「这张图 + 有效期 + 所属项目」生效，篡改任一参数都会被拒（`SIGNATURE_INVALID`）；过期后重新调用工具即可拿到新链接。签名不会放宽原有权限，也不能通过它读到其他项目的图片。

### 8.3 图片内容块：Agent 怎么真正「看到」图

仅给链接，Agent 未必会去下载；所以适配层会把结果里的图片自动转成 MCP 图片内容块：

- 一次返回中**最多前 3 张**图片以图片内容块（`ImageContent`）下发，内容取自 **`signed_thumb_url` 的缩略图**；
- 缩略图规则：**最长边 ≤1600px**，JPEG，体积尽量压到 **≤300KB**；
- 其余图片只保留链接，需要时由 Agent 自己下载；
- 结果末尾会追加一句文本说明：本批共几张、已附几张内容块、链接有效期。

这样通常无需额外动作，模型在工具结果里就能直接读到前 3 张图。需要看第 4 张及以后，或需要原始分辨率时，再取 `signed_url`。

**为什么默认是 1600px 而不是 1024px**：2026-11-16 用真实界面截图（1080p 与 2560×1440 HiDPI，覆盖表格数值、12px 辅助文字与错误提示）按同一套缩略图管线分别生成 1024 与 1600 两版做识别比对。1024 下表格数值与条目编号未见错读，但小字号辅助文字与 toast 提示明显发虚；1600 下清晰。按「准确率优先于省 token」的口径，默认保持 1600px、≤300KB。实测体积：1080p 截图 48–72KB，HiDPI 截图 69–114KB，都远低于 300KB，没有为了省体积而降分辨率的必要。

### 8.4 两种取图方式的取舍

| 方式 | 需要什么 | 适合 | 代价 |
| --- | --- | --- | --- |
| 图片内容块 | 无（工具结果自带） | 快速判断 UI 截图、BUG 现象、错误提示 | 最多 3 张、缩略图分辨率，占上下文 |
| `signed_thumb_url` | 一次 GET，15 分钟内有效 | 第 4 张及以后、需要重复查看 | 要自己发请求；过期需重新取 |
| `signed_url`（原图） | 一次 GET | 看清小字号文字、表格数值、细节 | 体积大，容易撑爆上下文 |

建议：先用内容块做粗判；需要读小字或核对表格数字时再单独下原图，并且一次只取需要的几张。不要把一批原图全塞进上下文。

### 8.5 上传图片

用 C5 或 C4 `COMPLETE` 时，`images` 传数组，每项 `{filename, content_base64}`（`content_base64` 可为纯 base64，也可带 `data:image/png;base64,` 前缀）：

```json
{
  "iteration_no": "IT-DEMO-0002",
  "type": "BUG",
  "title": "列表页在 1440 宽下按钮错位",
  "description": "截图见附件",
  "images": [
    {"filename": "bug-1440.png", "content_base64": "iVBORw0KGgoAAA..."}
  ],
  "idempotency_key": "<随机串>"
}
```

上传成功的图片会立刻出现在返回的 `images` 里，并在同一响应中按 8.3 的规则下发内容块。条目详情与反馈详情界面也会同步显示缩略图，可点击查看原图。

## 九、一个最小闭环

1. `c4_iteration_execute(action="LIST")`：看到状态为「已通过」的迭代。
2. `c4_iteration_execute(action="TAKE", iteration_no="<迭代编号>", idempotency_key="<随机串>")`：接取成功，返回任务包、生效记忆与进度概览。
3. `c6_iteration_progress_update(...)`：推进过程中刷新一句话进展。
4. `c5_iteration_item_submit(...)`：执行中登记负责人临时提出的新条目。
5. `c4_iteration_execute(action="COMPLETE", iteration_no="<迭代编号>", report_markdown="<完整 Markdown>", release_note={...}, idempotency_key="<随机串>")`：上报完成（`completion_report` 旧字段仍兼容）。
6. 负责人在界面确认研发完成，项目管理员发布，迭代闭环。

任何一步失败，按返回里的拒绝码处理；系统不会自动重试，也不会替 Agent 改业务状态。
