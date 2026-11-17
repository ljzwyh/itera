# itera Agent 使用教程

这份教程面向**已经接入成功**的使用者：Agent 连上 itera 之后，有哪些命令、什么时候调用、参数与返回怎么看，以及如何把命令串成完整流程。
还没连上？先看《接入教程》。遇到报错与拒绝码？看《故障排查》。

## 命令清单

八条命令与八个 MCP 工具一一对应。除 `C4 LIST` 与 `C8` 外，其余写操作都要带 `idempotency_key`。

| 命令 / 工具 | 用途 | 何时调用 | 关键参数 | 返回要点 |
| --- | --- | --- | --- | --- |
| **C1** `c1_feedback_evaluate` | 反馈池评估：给客户反馈写评估结论 | 问题反馈池有新反馈、需要判断值不值得做时 | `items[]`：`feedback_no` + `evaluation`；`idempotency_key` | 每条反馈的评估结果；条目不存在返回 `TARGET_NOT_FOUND` |
| **C2** `c2_workitem_evaluate` | 需求池评估：给需求/BUG 池条目写评估结论 | 池内条目需要补技术判断或风险说明时 | `items[]`：`item_no` + `evaluation`；`idempotency_key` | 每条条目的评估结果；池同时含需求与 BUG |
| **C3** `c3_iteration_create` | 创建迭代：从池内挑选条目组成草案 | 准备开启新一轮迭代时 | `goal_period`、`item_nos[]`、`deferred[]`、`idempotency_key` | 迭代编号、条目清单、未入选理由 `warnings` |
| **C4** `c4_iteration_execute` | 执行迭代：`LIST` / `TAKE` / `PACK` / `COMPLETE` | 先 `LIST` 看有什么，再 `TAKE` 接取；执行中 `PACK` 刷新；做完 `COMPLETE` | `action`；`TAKE/PACK/COMPLETE` 需 `iteration_no`；`PACK` 可带 `since` 增量；`COMPLETE` 传 `report_markdown`、`release_note`、`images` | `LIST` 给未闭环迭代与可否接取；`TAKE` 给任务包与记忆；`COMPLETE` 给报告缺节提示与报告链接 |
| **C5** `c5_iteration_item_submit` | 迭代条目登记：把对话中新提到的 BUG/需求变更登记进当前迭代 | 执行过程中负责人临时提出新问题时 | `iteration_no`、`type`、`title`、`description`、`conversation_summary`、`images`、`idempotency_key` | 新条目编号与详情；仅执行中且调用者是本迭代执行主理时可用 |
| **C6** `c6_iteration_progress_update` | 更新进展说明：覆盖本迭代的一句话进展 | 有阶段性进展、需要让看板刷新时 | `iteration_no`、`progress`、`expected_updated_at`、`idempotency_key` | 新进展与被覆盖的上一句；不改阶段与状态 |
| **C7** `c7_memory_propose` | 记忆提案：沉淀项目约束、规则、教训与背景 | 迭代中总结出可复用结论时 | `kind`（`constraint`/`rule`/`lesson`/`context`）、`content`、`tags`、`supersedes`、`idempotency_key` | `lesson`/`context` 立即生效；`constraint`/`rule` 待负责人确认 |
| **C8** `c8_usage_guide` | 使用教程与环境自检：返回教程内容，并回显身份与环境 | 刚接入时验证连通；不确定某类操作怎么用；需要确认「我是谁、连到哪、能做什么」 | 可选 `topic`：`接入` / `命令` / `流程` / `排查`；缺省返回使用教程全文 | 教程 Markdown + `identity` + `environment`（服务器版本、Agent、负责人、项目、工具数、文档版本）；只读无副作用 |

### C8 返回结构

```json
{
  "command": "C8",
  "command_name": "使用教程",
  "topic": "all",
  "tutorial": {
    "version": "1.1.0",
    "title": "使用教程",
    "markdown": "# itera Agent 使用教程 ...",
    "filename": "agent-usage.md",
    "download_path": "/docs/agent-usage.md"
  },
  "identity": {
    "kind": "agent",
    "agent": {"member_id": 12, "client_id": "agt_xxx", "name": "迭代助手"},
    "owner": {"member_id": 3, "name": "张三"},
    "roles": ["executor", "agent_member"],
    "effective_roles": ["executor", "agent_member"]
  },
  "environment": {
    "server_version": "1.0.0",
    "project": {"project_key": "demo", "name": "演示项目", "status": "ACTIVE"},
    "available_tools": 8,
    "doc_version": "1.1.0"
  }
}
```

`topic` 取值：

- `接入`：返回《接入教程》；
- `命令`：返回《使用教程》的命令清单；
- `流程`：返回《使用教程》的典型流程与最小闭环；
- `排查`：返回《故障排查》；
- 不传：返回《使用教程》全文。

## 典型流程

### 场景一：从反馈评估到创建迭代

适用于「池子里有反馈和条目，准备开一轮迭代」。

1. `C1` 评估问题反馈：确认哪些反馈值得转正。
2. 负责人在界面把反馈转正为需求/BUG 条目（转正由自然人操作，Agent 不做）。
3. `C2` 评估池内条目：补齐技术判断、风险与优先级。
4. `C3` 创建迭代草案：用 `item_nos` 选入，`deferred` 说明未入选理由，`goal_period` 写本轮目标。
5. 负责人在界面指定评审人并提交评审；评审通过后才能接取。

### 场景二：接取执行到完成上报

适用于「迭代已评审通过，Agent 要开始干活」。

1. `C4 LIST`：找到状态为「已通过」且 `takeable` 为真的迭代。
2. `C4 TAKE`：接取，拿到任务包、生效记忆与进度概览；执行主理记录到当前 Agent。
3. 执行过程中用 `C4 PACK`（可带 `since`）刷新任务包，避免漏掉新条目。
4. `C6` 刷新一句话进展，让看板保持最新。
5. 负责人临时提出问题时，用 `C5` 登记进当前迭代；需要截图就带 `images`。
6. `C4 COMPLETE`：提交完整 Markdown 完成报告、更新说明与报告图片。报告缺节只提示、不拦截，建议补齐后再交一次。
7. 负责人在界面确认研发完成，项目管理员发布，迭代闭环。

### 场景三：只做进展同步

任务包没变、只想让看板知道进度：直接 `C6`，带上 `expected_updated_at` 可避免覆盖他人的新进展（过期返回 `STALE_PROGRESS`，取最新后重试）。

### 场景四：沉淀项目记忆

迭代中总结出可复用结论时调用 `C7`：教训与背景（`lesson`/`context`）立即生效；约束与规则（`constraint`/`rule`）进入待确认，由负责人确认后生效。需要取代旧记忆时用 `supersedes`。

### 场景五：接入自检与用法查询

不确定怎么用，或刚换了一个客户端，先调 `C8`：一次调用同时确认身份、项目、可用工具数与教程内容。归档项目调用 `C8` 会返回 `PROJECT_ARCHIVED`，这属于预期行为。

## 幂等与重试

- 写命令都要带 `idempotency_key`：每次操作生成一个新的随机字符串；**重试时沿用同一个**，系统返回第一次的结果，不会重复执行。
- `C4 LIST`、`C8` 是只读命令，不需要幂等键。
- 系统不会自动重试，也不会替 Agent 改业务状态；失败时按返回的拒绝码处理。

## 图片附件与取图

### 图片挂在哪、限制是什么

图片可以挂在四类对象上，工具返回里的 `images` 就是这些对象上的图片：

| 挂载对象 | `owner_type` | 从哪里产生 |
| --- | --- | --- |
| 问题反馈 | `feedback` | 客户在公开反馈页提交截图（无需登录），或内部补充 |
| 需求/BUG 条目 | `work_item` | 条目详情上传；C5 登记条目时随条目上传 |
| 迭代条目登记 | `work_item` | C5（`images` 参数） |
| 完成报告 | `report` | C4 `COMPLETE`（`images` 参数） |

限制（服务端强制，超出直接拒绝，不会静默截断）：

- 单条最多 **6 张**，单张不超过 **10MB**。
- 只接受 **jpg / jpeg / png / webp / gif**；服务端按文件头识别真实类型，改扩展名无效，可执行内容会被拒绝。
- 文件名由服务端生成随机值，按项目与条目分目录存放，不可猜测。

### 返回结构里的 `images`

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
- 签名只对「这张图 + 有效期 + 所属项目」生效，篡改任一参数都会被拒（`SIGNATURE_INVALID`）；过期后重新调用工具即可拿到新链接。

### 图片内容块：Agent 怎么真正「看到」图

仅给链接，Agent 未必会去下载；所以适配层会把结果里的图片自动转成 MCP 图片内容块：

- 一次返回中**最多前 3 张**图片以图片内容块下发，内容取自 `signed_thumb_url` 的缩略图；
- 缩略图规则：最长边 ≤1600px，JPEG，体积尽量压到 ≤300KB；
- 其余图片只保留链接，需要时由 Agent 自己下载；
- 结果末尾会追加一句文本说明：本批共几张、已附几张内容块、链接有效期。

需要看第 4 张及以后，或需要原始分辨率时，再取 `signed_url`。建议先用内容块做粗判；需要读小字或核对表格数字时再单独下原图，一次只取需要的几张。

### 上传图片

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

上传成功的图片会立刻出现在返回的 `images` 里，并在同一响应中按上面的规则下发内容块。

## 推荐话术

接取：

> 去 itera 看看有没有已评审通过、可以接取的迭代。如果有，接取它，然后把任务包里的条目、项目记忆和进度概览整理给我。

完成：

> 这轮迭代做完了。请按六节骨架写一份完整的 Markdown 完成报告（迭代概述、范围与条目清单、产品设计、技术实现、测试与验收、遗留与风险），再写一段外部更新说明。然后调用 C4 COMPLETE，把报告和更新说明一起提交。

补充：

> 如果完成报告缺节，系统只会提示，不会拦截。请把缺少的节补全后再提交一次。

查用法：

> 调用 c8_usage_guide，把命令清单和典型流程归纳给我；顺便确认当前连的是哪个项目、用的是哪个 Agent。

## 最小闭环

1. `c4_iteration_execute(action="LIST")`：看到状态为「已通过」的迭代。
2. `c4_iteration_execute(action="TAKE", iteration_no="<迭代编号>", idempotency_key="<随机串>")`：接取成功，返回任务包、生效记忆与进度概览。
3. `c6_iteration_progress_update(...)`：推进过程中刷新一句话进展。
4. `c5_iteration_item_submit(...)`：执行中登记负责人临时提出的新条目。
5. `c4_iteration_execute(action="COMPLETE", iteration_no="<迭代编号>", report_markdown="<完整 Markdown>", release_note={...}, idempotency_key="<随机串>")`：上报完成。
6. 负责人在界面确认研发完成，项目管理员发布，迭代闭环。

任何一步失败，按返回里的拒绝码处理；系统不会自动重试，也不会替 Agent 改业务状态。

文档版本：`{{AGENT_DOC_VERSION}}`
