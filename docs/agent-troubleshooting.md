# itera Agent 故障排查

先按「接入失败自查」逐项排除，再看拒绝码表。所有判断都给了可执行的自查动作，不需要靠猜。
涉及项目成员、归档状态、密钥轮换等需要权限的操作，请按文中写明的入口自行确认或发起。

## 接入失败自查

### 1. 凭证错误或已失效

**现象**：`UNAUTHENTICATED`（401），或 MCP 客户端提示 401 / 连接被拒。

**常见原因**：

- token 只复制了 secret，漏了 `client_id.` 前缀，或多复制了空格、引号。
- Agent 被停用，或密钥已被轮换，旧 token 立即失效。
- 把自然人登录态当成了 Agent token。

**怎么自查**：

1. 确认 token 是 `client_id.secret` 整串，中间有且只有一个点，放在 `Authorization: Bearer` 后。
2. 用最小请求验证：`GET /commands/c7`（带同一个 token）。返回 200 且带 `identity` 说明凭证有效；返回 `UNAUTHENTICATED` 说明凭证本身有问题。
3. 在「成员与设置 → Agent 成员」核对这个 Agent 的状态是否为「启用」。若是停用，先启用再试。
4. 如果近期轮换过密钥，旧 token 已作废；用弹窗里新给的 token（或重新轮换后下载配置）。

### 2. 项目成员缺失

**现象**：`NOT_MEMBER_OF_PROJECT`（403），通常发生在首次接入或换项目之后。

**常见原因**：

- Agent 的所属自然人还不是该项目成员。
- 请求里带了 `X-Project-Key`，但和 Agent 所属项目不一致。
- 用 A 项目的 Agent 凭证去访问 B 项目的地址。

**怎么自查**：

1. 在「成员与设置 → 自然人成员」确认 Agent 的负责人出现在列表里且状态启用。
2. 核对客户端配置里的服务地址是否就是该项目所在实例；一个 Agent 只属于签发它的项目。
3. 直接调 `GET /commands/c7`，看返回的 `environment.project.project_key` 是不是你要操作的项目。
4. 负责人不在项目里时，由项目管理员在「自然人成员」里添加后再重试。

### 3. 项目已归档

**现象**：`PROJECT_ARCHIVED`（403），公开反馈页或图片链接则可能是 410。

**常见原因**：

- 项目已被管理员归档，所有 Agent 命令（含只读的 `C7`）都会被拒。
- 前端或脚本仍停留在归档前的项目上下文。

**怎么自查**：

1. 调 `GET /commands/c7`，若返回 `PROJECT_ARCHIVED`，说明该项目当前是归档状态。
2. 在项目切换列表打开「显示已归档」，确认项目是否带「已归档」标记。
3. 需要继续操作时，由该项目管理员在「成员与设置 → 危险操作」里恢复项目；恢复后 Agent 命令立即可用，无需重新签发凭证。
4. 只是查看历史数据时，用有权限的自然人账号进入只读视图，不要继续让 Agent 写数据。

### 4. 网络与反向代理

**现象**：MCP 客户端连不上、超时，或返回 `UPSTREAM_UNAVAILABLE` / `UPSTREAM_INVALID_RESPONSE`；有时表现为 404、502、连接被重置。

**常见原因**：

- 地址或端口写错，或服务未启动。
- 反向代理没有放行 `/mcp`，或没有转发 `Authorization` 头。
- 代理缓冲/超时过短，长请求被截断；HTTP/2 与 Streamable HTTP 兼容问题。
- 证书不被客户端信任（自签名 HTTPS）。

**怎么自查**：

1. 先打健康检查：`GET /api/health`，返回 `{"ok": true}` 说明服务本身可达。
2. 再打 MCP 端点：`POST /mcp`（无凭证应返回 401，而不是 404/502）。401 说明路由通了，404 说明代理没转发到 `/mcp`。
3. 检查代理是否保留 `Authorization` 与 `Content-Type` 头，是否对 `/mcp` 关闭了响应缓冲，超时是否大于 120 秒。
4. 用 `curl -i` 直连服务地址绕过代理，对比是否还失败，以区分服务端与代理问题。
5. HTTPS 场景确认客户端信任链；临时可用 HTTP 内网地址验证，但不要把 token 发到不受信任的地址。
6. 本地接入还要确认 `ITERA_SERVER_URL` 指向服务根地址（不带 `/mcp`），且本机能访问该地址。

### 5. 签名链接失效

**现象**：图片打不开，返回 `SIGNATURE_EXPIRED`、`SIGNATURE_INVALID`，或使用归档项目的图片链接返回 410。

**常见原因**：

- 签名链接默认只有 15 分钟有效期，链接放过期了。
- 链接被复制时截断、转义，或手动改了 `exp`/`sig`。
- 图片已被删除，或所属项目已归档。
- 服务端 `ITERA_PUBLIC_URL` 配成了 `localhost`/`0.0.0.0`，外网 Agent 拿到的绝对地址不可达。

**怎么自查**：

1. 重新调用产生该图片的命令（`C3 LIST/TAKE/PACK`、`C4`、`C11`、`C8`/`C9` 详情等），拿新的 `signed_url` / `signed_thumb_url`。
2. 确认链接完整、没有被换行或 HTML 转义；签名链接不需要再带 `Authorization`。
3. 相对路径 `thumb_url` / `original_url` 必须带 Bearer 读取，且只能读本项目图片。
4. 外网访问失败但内网正常时，检查部署环境的 `ITERA_PUBLIC_URL` 是否为对外可访问的 http(s) 基址。

## 拒绝码速查

### 权限类

| 拒绝码 | 含义 | 常见原因 | 怎么自查 |
| --- | --- | --- | --- |
| `UNAUTHENTICATED` | 凭证缺失、格式不对或已失效 | token 不完整、Agent 停用、密钥已轮换 | 用同一 token 调 `GET /commands/c7`；核对是否 `client_id.secret` 整串、Agent 是否启用 |
| `NOT_MEMBER_OF_PROJECT` | 凭证对不上项目，或负责人不是本项目成员 | 负责人未加入项目、跨项目使用凭证 | 看 `C7` 回显的项目标识；在「自然人成员」确认负责人状态 |
| `FORBIDDEN` | 缺少该命令所需角色，或操作只限自然人 | Agent 没勾「执行成员」；尝试了仅自然人的操作；无功能角色成员调 `C11`；Agent 或所属自然人任一方无功能角色调 `C11`；非项目负责人的 Agent 调 `C3 RELEASE` 或 `C19` | 看错误 `details.required_role`；在「Agent 成员」核对角色与负责人角色；C10 反馈提交不检查功能角色，C11 需求/BUG 需 Agent 与所属自然人均有功能角色（含提交者）；发布需项目负责人角色及其名下 Agent；发布版本号修正仅项目负责人本人或其所属 Agent（开关开启） |
| `NOT_ITERATION_OWNER` | 只有本迭代执行主理可以操作 | 换了一个 Agent 顶替，或迭代被别的 Agent 接取 | 用 `C3 LIST` 看 `is_executor`；必须用接取该迭代的同一个 Agent 凭证 |
| `PROJECT_MISMATCH` | 项目上下文或迭代归属不一致 | 迭代编号属于其他项目；请求项目头与凭证不匹配 | 核对 `iteration_no` 前缀与 `C7` 回显的项目；不要跨项目复用编号 |
| `AGENT_CREDENTIAL_NOT_ALLOWED` | Agent 凭据调用了 `/api` 人类接口 | 拿 Agent token 直连网页接口；复用了人类登录态 | 改走 C1–C20 或 MCP（`/commands/*`、`/mcp`）。Agent 不得复用所属自然人的 Cookie/会话令牌；需要以自然人身份登记时应由本人操作或改用 C10/C11/C12 代提交 |
| `TITLE_TOO_LONG` / `CONTENT_TOO_LONG` | 标题或正文超过长度上限 | 标题 >200 字符，描述/验收口径 >20000 字符 | 按 `details.max_chars` 裁剪后重试；公开反馈页与成员端表单 maxlength 已对齐 |
| `IMAGE_NOT_ATTACHABLE` | 附件不能挂到目标对象 | image_id/file_id 属于其他对象，或不是当前 Agent 上传的暂存附件 | 用当前 Agent 先走 C20 上传，再在同一 Agent 的 C10/C11/C4 中传 `attachment_ids` |
| `TOO_MANY_IMAGES` | 单个对象附件超过 6 个 | 暂存附件与已有附件合计超过上限（图片与文件统一计数） | 减少 `attachment_ids`，或先删除不需要的附件再重试 |
| `EXECUTOR_ROLE_REQUIRED` | 责任主理或实际执行者已失去执行角色，迭代写操作被拒 | 自然人角色被收回、Agent 被停用或角色被收回 | 让本人恢复角色，或由项目负责人在迭代详情「更换主理 / 重置迭代」应急处置 |

### 状态类

同一项目可并存多个草案、待评审、已通过迭代；唯一性只作用于执行中（`IN_EXECUTION`）迭代——同一时间只能有一个。创建迭代、提交评审、评审通过都不占用执行名额。

| 拒绝码 | 含义 | 常见原因 | 怎么自查 |
| --- | --- | --- | --- |
| `ITERATION_NOT_APPROVED` | 迭代还没评审通过，不能接取或取任务包 | 草案或待评审状态就调用 `TAKE`/`PACK` | `C3 LIST` 看状态与 `takeable`；先在界面完成评审 |
| `ITERATION_CLOSED` | 迭代状态不允许该操作（已闭环，或已确认完成后追加条目） | 对已收口迭代继续执行或登记；对已确认研发完成的迭代调用 `ADD_ITEMS` | 换一个活跃迭代；追加池内条目需迭代为 `DRAFT`、`PENDING_REVIEW` 或执行中且尚未确认完成 |
| `ITERATION_GOAL_LOCKED` | 目标描述已锁定 | 已确认研发完成、已发布或已中止后仍调用 C15 或界面「修改目标」 | 目标锁定是完成口径的一部分；完成报告草稿（未确认研发完成）阶段不会锁定，可直接用 C15 修改；已锁定需重置迭代后调整 |
| `PROJECT_HAS_RUNNING_ITERATION` | 项目已有执行中迭代 | 想接取另一个已通过迭代，但当前执行中迭代还没完成或中止 | 用 `C3 LIST` 看 `takeable` 与当前执行中迭代；先完成或中止该迭代，再接取下一个 |
| `COMPLETION_REPORT_REQUIRED` | 缺少完成报告，不能确认或发布 | 还没 `C3 SUBMIT_REPORT` 就调用 `C3 CONFIRM`，或迭代无报告就要发布 | 先 `C3 SUBMIT_REPORT` 提交六节齐全的报告草稿与记忆评估，再由责任主理确认；发布前同样需要报告 |
| `COMPLETION_REPORT_INCOMPLETE` | 完成报告缺节 | 报告标题未覆盖六节骨架中的某些小节 | 按 `details.missing_sections` 补齐后重新 `C3 SUBMIT_REPORT`，再确认或发布 |
| `ITEM_DIFF_REQUIRED` | 提交完成报告时没有逐条登记实现差异 | `items_diff` 缺失、为空，或漏了某些条目 | 按 `details.missing` 补上每个条目的 `{item_no, diff}`；`diff` 只能是「一致」或「差异」 |
| `ITEM_DIFF_NOTE_REQUIRED` | 选择「差异」但没有写差异说明 | `diff=差异` 时 `note` 为空 | 按 `details.missing` 补写最终实际实现方案与需求的差异原因 |
| `ITEM_DIFF_UNKNOWN_ITEM` | 实现差异包含不属于本迭代的条目 | 条目编号拼错，或引用已移出的条目 | 用 `C3 PACK` / 迭代详情重新取当前条目编号 |
| `REPORT_OUTDATED` | 完成报告提交后条目有新增或原文变化 | 报告草稿提交后又加入了池内条目，或需求原文被源头修改 | 重新提交一次 `C3 SUBMIT_REPORT`（带上当前全部条目的实现差异），再确认完成 |
| `WORK_ITEM_LOCKED` | 已完成/已关闭条目只读 | 对 DONE/CLOSED 条目调用 PATCH、C12、C1 评估或版本回退 | 历史结果已冻结；确需更正请补充说明或新建条目 |
| `WORK_ITEM_CLOSED` / `WORK_ITEM_MERGED` / `WORK_ITEM_ALREADY_MERGED` | 条目已关闭或已合并 | 重复关闭、重复合并，或对已合并条目再操作 | 用 C9 查看当前状态与 `merged_into`；已合并条目只保留只读快照 |
| `ITEM_DELIVERED` | 条目已提交完成报告，进入验收阶段 | 对执行中且已提交报告的条目执行关闭 | 已完成交付的条目不能再关闭；如需变更请走补充说明或新建条目 |
| `ITEM_LOCKED_FOR_REMOVAL` | 已废弃 | 旧版本在报告提交后拒绝移出 | 现已允许移出：人工移出只做「报告可能已过期」软提示，Agent（C18）移出会置 `report_needs_resubmit` 强制重交；重新提交完成报告即可继续确认/发布 |
| `REMOVE_REQUEST_REQUIRED` | 执行主理不能单方面移出条目 | 执行主理直接调用 C18 或界面移出 | 由项目负责人或需求管理员执行移出；执行主理可先发起移出请求 |
| `AGENT_FEEDBACK_PROMOTE_DISABLED` | 本项目未允许 Agent 自主转正 | 项目设置 `allow_agent_feedback_promote` 为关闭（默认） | 由具备转正权限的自然人在页面转正，或由项目负责人确认是否开启该开关 |
| `AGENT_FEEDBACK_CLOSE_DISABLED` | 本项目未允许 Agent 代结案反馈 | 项目设置 `allow_agent_feedback_close` 为关闭（默认） | 由具备结案权限的自然人在页面结案，或由项目负责人确认是否开启该开关 |
| `FEEDBACK_CLOSE_CONFIRMATION_REQUIRED` | Agent 代结案缺少所属自然人的明确确认证据 | 未传 `owner_confirmed=true`，或 `owner_confirmation_note` 为空 | 请所属自然人在会话中明确表示可以结案，再补上 `owner_confirmed=true` 与确认原话后重试 |
| `INVALID_CLOSE_REASON` | 反馈结案原因不合法 | `reason` 不在「非问题 / 无法复现 / 重复 / 提交方撤回」内 | 按 `details.allowed` 选择原因后重试 |
| `FEEDBACK_ALREADY_PROMOTED` / `FEEDBACK_CLOSED` | 反馈已转正或已关闭 | 对已转正/已结案反馈重复转正 | 用 C8 查看反馈状态与 `promoted_to`；不会产生重复条目 |
| `OWNER_CONFIRMATION_REQUIRED` | Agent 代确认缺少所属自然人的明确确认证据 | 未传 `owner_confirmed=true`，或 `owner_confirmation_note` 为空 | 由所属自然人在会话中明确确认研发验收完成后，补上 `owner_confirmed=true` 与确认表述原文后重试 |
| `REVIEW_CONFIRMATION_REQUIRED` | Agent 代评审缺少评审人所属自然人的明确确认证据 | 未传 `proxy_confirmed=true`，或 `proxy_confirmation_note` 为空 | 请评审人所属自然人在会话中明确给出评审意见，再补上 `proxy_confirmed=true` 与确认表述原文；不得推断或编造 |
| `RELEASE_CONFIRMATION_REQUIRED` | Agent 代发布缺少项目负责人的明确确认证据 | 未传 `owner_confirmed=true`，或 `owner_confirmation_note` 为空 | 请项目负责人在会话中明确表示可以发布，再补上 `owner_confirmed=true` 与确认表述原文后重试 |
| `RELEASE_VERSION_REQUIRED` | 发布迭代未填写发布版本号 | `C3 RELEASE` 或界面发布时 `release_version` 为空或纯空白 | 填写版本号（如 `1.13.1`、`2026.12.08`、`v1.13.1`）后重试；版本号只记录、不限格式，发布后普通编辑不可修改，确需修正或补录走 C19 |
| `RELEASE_VERSION_TOO_LONG` | 发布版本号超过长度上限 | 传入的版本号超过 100 字符 | 缩短到 100 字符以内后重试；版本号只裁剪首尾空白，中间空格与前缀原样保留 |
| `RELEASE_VERSION_DUPLICATED` | 同一项目内发布版本号重复 | 本项目已有其他已发布迭代使用同一版本号 | 换一个未使用过的版本号；`details.iteration_no` 会给出占用该版本号的迭代 |
| `PROJECT_PROXY_REVIEW_DISABLED` | 本项目已关闭 Agent 代评审 | 项目设置中 `allow_iteration_review_proxy` 为不允许 | 这是项目配置限制，不是 Agent 缺角色；请评审人本人在界面完成评审，或由项目负责人确认是否开启该开关 |
| `PROJECT_PROXY_CONFIRM_DISABLED` | 本项目已关闭 Agent 代确认研发完成 | 项目设置中 `allow_completion_confirm_proxy` 为不允许 | 这是项目配置限制，不是 Agent 缺角色；请执行主理所属自然人在界面确认，或由项目负责人确认是否开启该开关 |
| `PROJECT_PROXY_RELEASE_DISABLED` | 本项目已关闭 Agent 代发布 | 项目设置中 `allow_release_proxy` 为不允许 | 这是项目配置限制，不是 Agent 缺角色；请项目负责人在界面发布，或由项目负责人确认是否开启该开关 |
| `AGENT_ABORT_DISABLED` | 本项目未允许 Agent 代为中止迭代 | 项目设置中 `allow_abort_proxy` 为不允许（默认关闭） | 这是项目配置限制，不是 Agent 缺角色；请项目负责人在界面中止，或由项目负责人确认是否开启该开关 |
| `ABORT_CONFIRMATION_REQUIRED` | Agent 代中止缺少项目负责人的明确授权证据 | 未传 `owner_confirmed=true`，或 `owner_confirmation_note` 为空 | 请项目负责人在会话中明确表示可以中止，再补上 `owner_confirmed=true` 与授权原话后重试 |
| `ABORT_REASON_REQUIRED` | Agent 代中止缺少中止原因 | `reason` 为空或只有空白 | 补充非空的中止原因后重试 |
| `ITERATION_NOT_RELEASED` | 修正发布版本号时迭代尚未发布 | 对草案、待评审、执行中等非已发布迭代调用 C19 | 仅已发布迭代可修正；先用 `C3 LIST`/`C9` 确认迭代状态 |
| `RELEASE_VERSION_REASON_REQUIRED` | 修正发布版本号缺少原因 | `reason` 为空或只有空白 | 补充非空的修正原因后重试；原因会写入审计与时间线 |
| `PROJECT_PROXY_RELEASE_VERSION_FIX_DISABLED` | 本项目已关闭 Agent 代修正发布版本 | 项目设置中 `allow_release_version_fix_proxy` 为不允许（默认关闭） | 这是项目配置限制，不是 Agent 缺角色；请项目负责人在迭代详情修正，或确认是否开启该开关 |
| `RELEASE_VERSION_FIX_CONFIRMATION_REQUIRED` | Agent 代修正缺少项目负责人的明确确认证据 | 未传 `owner_confirmed=true`，或 `owner_confirmation_note` 为空 | 请项目负责人在会话中明确表示可以修正后，补上 `owner_confirmed=true` 与确认原话再重试 |
| `SELF_REVIEW_DISABLED` | 本项目未允许创建者自评审 | 迭代创建者本人对自建迭代提交 `APPROVE`，且 `allow_self_review` 为不允许 | 由其他具备评审权限的成员评审通过；创建者提交 `REJECT` 不受限；确需自评审时由项目负责人开启 `allow_self_review` |
| `STALE_PROGRESS` | 进展已被更新，提交内容过期 | 并发写进展，或本地缓存的 `expected_updated_at` 过旧 | 重新 `C3 PACK`/读取最新进展，拿新的 `updated_at` 后重试 |
| `INVALID_ITERATION_STATUS` | 当前状态不允许该操作 | 对非草案提交评审、对非研发完成迭代发布 | 按返回的 `status` 对照迭代状态机，换到允许的阶段再操作 |
| `ITEM_NOT_AVAILABLE` | 条目已不在池内待处理状态 | 条目被其他迭代占用、已关闭或已转正 | 重新拉取池内条目，去掉 `blocked` 中的编号再建草案 |
| `ITEM_ALREADY_IN_ITERATION` | 条目已属于另一个迭代 | 同一需求不能同时出现在多个迭代中 | 从 `details.iteration_no` 确认归属；先移除或换用未占用条目 |

> **C3 COMPLETE 已彻底移除（REQ-itera-0074）**：MCP action 枚举不再包含 `COMPLETE`，直接请求 `/commands/c3/complete` 会返回 404 或明确的未知动作错误，不再返回 `COMPLETE_MERGED_INTO_CONFIRM`。旧调用请改为：先 `C3 SUBMIT_REPORT` 提交六节齐全的报告、逐条 `items_diff` 与 `memory_review`，再由责任主理 `C3 CONFIRM` 确认研发完成。

### 参数类

| 拒绝码 | 含义 | 常见原因 | 怎么自查 |
| --- | --- | --- | --- |
| `IDEMPOTENCY_KEY_REQUIRED` | 写命令没有带幂等键 | 漏传 `idempotency_key` | 生成一个新的随机字符串；重试沿用同一个 |
| `MISSING_FIELDS` / `MISSING_*` | 必填参数缺失 | 少传标题、描述、编号、目标描述等；`MISSING_ITERATION_NO`、`MISSING_ITEMS` 等属同类；`C10`/`C11` 缺三要素 | 按错误里点名的字段补齐；三要素是「用户是谁、什么场景、要解决什么」（`details.missing` 为中文清单）；`C1` 的 `items` 不能为空；`C14`/`C15` 必须提供 `iteration_no`，`C15` 的 `goal_period` 不能为空 |
| `GOAL_TOO_LONG` | 目标描述超过长度上限 | `goal_period` 超过 1000 字 | 精简到 1000 字以内再提交 |
| `INVALID_STATUS` | 查询的反馈/条目状态不在允许范围 | 传了自定义状态或拼错 | 反馈用 `RECEIVED`/`TRIAGING`/`NEED_INFO`/`PROMOTED`/`CLOSED` 或对应中文；条目用 `PENDING`/`SCHEDULED`/`DONE`/`CLOSED` 或对应中文；看 `details.allowed` |
| `INVALID_ITEM_TYPE` | 查询或提交的条目类型不支持 | `type` 不是 `REQ`/`BUG`（或「需求/缺陷」） | 改成受支持的类型；`C9` 查询可省略 `type` 表示全部 |
| `ITERATION_NOT_FOUND` | 按迭代筛选时迭代不存在 | 迭代编号拼错，或不属于当前项目 | 用 `C3 LIST` 或 `C9` 不带 `iteration_no` 确认迭代编号 |
| `TARGET_NOT_FOUND` | 查询单条反馈/条目时编号不存在 | 编号拼错、已被清理，或属于其他项目 | 先用 `C8`/`C9` 列表带关键字查找，再按返回的编号取详情 |
| `INVALID_REQUEST` | 请求体不符合接口 schema | 字段类型错、枚举值不在允许范围 | 对照《使用教程》的参数列；`type` 只能是 `REQ`/`BUG`，`action` 只能是 `LIST`/`SUBMIT_REVIEW`/`ADD_ITEMS`/`TAKE`/`PACK`/`REVIEW`/`SUBMIT_REPORT`/`CONFIRM`/`RELEASE`/`UPDATE_RELEASE_NOTE`/`ABORT` |
| `NO_ITEMS` / `NO_AVAILABLE_ITEMS` | 没有可组成迭代的条目 | `item_nos` 为空，或池内没有待处理条目 | 先评估并准备池内条目；`C2` 至少选 1 条 |
| `DUPLICATE_ITEMS` | 条目清单里有重复编号 | `item_nos` 重复填写 | 去重后再提交 |
| `INVALID_REPORT` | 完成报告为空或格式不对 | `report_markdown` 为空，传了无法解析的对象 | 传完整 Markdown 字符串，或 `{ "markdown": "..." }` 对象 |
| `INVALID_RELEASE_NOTE` | 更新说明格式不对 | `release_note` 既不是分组对象也不是文本 | 传 `{ "add": [], "fix": [], "adjust": [] }` 或纯文本 |
| `RELEASE_NOTE_REASON_REQUIRED` | 订正更新说明缺少原因 | `reason` 为空或只有空白 | 说明为什么需要订正；原因会写入版本历史与审计 |
| `RELEASE_NOTE_VERSION_CONFLICT` | 更新说明已被他人修改 | 传入的 `expected_version_no` 与当前版本不一致 | 重新用 `C3 LIST` 读取最新 `release_note.version_no`，确认内容后再提交 |
| `ITERATION_NOT_RELEASED` | 订正更新说明时迭代尚未发布 | 对草案、待评审、执行中或研发完成的迭代调用 `UPDATE_RELEASE_NOTE` | 仅已发布迭代可订正；先确认迭代状态 |
| `INVALID_TOPIC` | `C7` 的主题不在支持范围 | 传了未定义的主题词 | 只用 `接入` / `命令` / `流程` / `排查`，或省略 `topic` 取全文 |

### 记忆类

| 拒绝码 | 含义 | 常见原因 | 怎么自查 |
| --- | --- | --- | --- |
| `MEMORY_DUPLICATE` | 已存在完全相同内容的记忆 | 每轮重复提交同一条经验 | 直接复用 `details.memory_no`；旧口径被替代时用 `supersedes` |
| `MEMORY_CONFIRMATION_REQUIRED` | Agent 代确认缺少所属自然人的明确确认证据 | 未传 `owner_confirmed=true`，或 `owner_confirmation_note` 为空 | 请提案 Agent 的所属自然人在会话中明确确认，再补上原话重试；不得推断或编造 |
| `MEMORY_NOT_PENDING` | 该记忆已不是待确认状态 | 已被确认、驳回或取代 | 用 `C6 action=LIST status=pending` 查看当前待确认项 |
| `MEMORY_REVIEW_REQUIRED` | 提交完成报告时缺少记忆评估，或确认时该迭代没有评估留痕 | `C3 SUBMIT_REPORT` 未传 `memory_review` / 缺少 `decision`；历史数据直接 `C3 CONFIRM` | 在 `C3 SUBMIT_REPORT` 中同时传 `memory_review`（`UPDATED` + `memory_nos`，或 `SKIPPED` + `reason`）；历史数据可先用 `C6 EVALUATE` 补录 |
| `MEMORY_REVIEW_NOT_AVAILABLE` | 迭代状态不满足记忆评估补录 | 迭代还在草案或待评审 | 进入执行中、研发完成（`DEV_DONE`）或发布后再用 `C6 EVALUATE` |
| `MEMORY_REVIEW_REASON_REQUIRED` | 决定不更新记忆但没写原因 | `decision=SKIPPED` 时 `reason` 为空 | 用一句话说明本轮为何没有产生新记忆，便于回溯 |
| `MEMORY_REVIEW_EMPTY` | 决定更新记忆但没列出记忆编号 | `decision=UPDATED` 时 `memory_nos` 为空或重复 | 先 `C6 PROPOSE`，再把本轮新增/更新的 `memory_no` 填进 `memory_nos` |
| `MEMORY_REVIEW_INVALID_MEMORY` | 列出的记忆不属于本轮或本 Agent | 把无关的旧记忆算作本轮产出 | 只填本轮迭代来源、本 Agent 或本 Agent 所属自然人的记忆 |

### 归档类

| 拒绝码 | 含义 | 常见原因 | 怎么自查 |
| --- | --- | --- | --- |
| `PROJECT_ARCHIVED` | 项目已归档，Agent 命令一律拒绝 | 项目被管理员归档，前端仍停在旧上下文 | `C7` 返回该码即确认；在项目切换里打开「显示已归档」核对状态 |
| `PROJECT_ALREADY_ARCHIVED` | 项目已经是归档状态 | 重复归档 | 无需重复操作；需要写入时先恢复 |
| `PROJECT_NOT_ARCHIVED` | 项目未归档，无需恢复 | 对正常项目点了恢复 | 确认当前项目状态后再操作 |

归档项目的公开反馈页与图片链接直接返回 **410**，不再返回 404；这是对外入口关闭的正常表现，不是路径写错。

### 图片类

| 拒绝码 | 含义 | 常见原因 | 怎么自查 |
| --- | --- | --- | --- |
| `TOO_MANY_IMAGES` | 单条附件超过 6 个 | 一次传了 7 个以上附件（图片与文件合计） | 先删掉不需要的附件，分条或分批上传（`C4`/`C11` 同规则） |
| `IMAGE_TOO_LARGE` | 单张图片超过 10MB | 原图未压缩 | 压缩到 10MB 以内重传 |
| `FILE_TOO_LARGE` | 单个文件超过 50MB | 日志、录屏或压缩包过大 | 压缩、裁剪或拆分后重传；上限可用 `ITERA_MAX_FILE_BYTES` 调整 |
| `INVALID_FILE_TYPE` | 文件类型不允许或内容与扩展名不符 | 上传了脚本/可执行/html/svg，或伪装扩展名 | 改用允许的图片、PDF、Office、文本/日志、zip、mp4/webm 类型 |
| `INVALID_IMAGE_TYPE` | 文件头不是 jpg/jpeg/png/webp/gif | 改了扩展名，或传了 svg、pdf 等 | 用受支持格式重新导出，不能只改后缀 |
| `INVALID_IMAGE` | 图片内容无法解析 | base64 损坏、内容为空、带错前缀 | 检查 `content_base64` 是否完整；可保留或去掉 `data:image/png;base64,` 前缀 |
| `IMAGE_NOT_FOUND` / `IMAGE_FILE_MISSING` | 图片不存在或文件缺失 | 图片已删除、链接来自其他项目、存储目录被清理 | 重新调用产生图片的命令；确认读取的是本项目图片 |
| `SIGNATURE_EXPIRED` | 签名链接过期 | 超过 15 分钟未使用 | 重新调用工具拿新的 `signed_url` |
| `SIGNATURE_INVALID` | 签名校验失败 | 链接被截断、改写，或跨项目使用 | 用返回的完整签名链接原样访问；不要手动改参数 |

### MCP 传输层

| 拒绝码 | 含义 | 常见原因 | 怎么自查 |
| --- | --- | --- | --- |
| `UPSTREAM_UNAVAILABLE` | 适配层请求 itera 失败 | 服务未启动、地址/端口错、代理不可达 | 先查 `GET /api/health`，再查 `/mcp` 是否返回 401 而不是 404/502 |
| `UPSTREAM_INVALID_RESPONSE` | itera 返回了非 JSON | 代理返回了 HTML 错误页、登录页或网关错误 | 看错误里的 `http_status` 与响应片段；修正代理转发与路径 |
| `HTTP_ERROR` | 未归类的上游错误 | 服务端异常或代理改写响应 | 用 HTTP 直接调 `/commands/*` 复现，拿到原始状态码与错误体 |

## 管理员账号无法登录

**现象**：用超管账号登录提示账号或密码错误，或提示账号已停用。

**常见原因**：

- 默认密码 `admin123` 已经在「系统管理 → 账号」里改过，当前输入的是旧密码。
- 密码由部署时的环境变量设置过，升级到 1.4.1 后环境变量不再生效，密码以数据库为准。
- 超管账号被误改或停用（仅超管本人可改自己的密码，其他管理员无权操作超管账号）。

**怎么处理**：

1. 还有超管能登录时，让他进入「系统管理 → 账号」，在自己那一行点「修改密码」。
2. 所有超管都进不去时，SSH 登录部署机执行：

```bash
docker exec <容器名> python /app/reset_admin_password.py
```

3. 命令执行后超管密码恢复为 `admin123`，该账号的旧会话立即失效；用 `admin` / `admin123` 重新登录，并马上在「系统管理 → 账号」中改成自己的密码。
4. 重置只修改超管密码，不改账号名、项目与业务数据；容器名按实际部署填写，默认是 `itera`。

---

文档版本：`{{AGENT_DOC_VERSION}}`（更新日期：2026-12-11）
