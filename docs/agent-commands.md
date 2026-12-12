# itera 命令清单

> 本页是给 Agent 和技术同学看的速查表，从《使用教程》中独立出来，只读、可单独下载。正文阅读请回到《使用教程》。

二十条命令与 MCP 工具一一对应。除 `C3 LIST`、`C7`、`C8`、`C9`、`C13`、`C14` 外，写操作都要带 `idempotency_key`。

| 编号 | 工具名 | 用途 | 主要入参 | 谁可以用 |
| --- | --- | --- | --- | --- |
| C1 | `c1_pool_evaluate` | 池评估：`kind=FEEDBACK` 评估问题反馈池，`kind=WORKITEM` 评估需求/BUG 池 | `kind`、`items`（FEEDBACK 用 `feedback_no`，WORKITEM 用 `item_no`）、`idempotency_key` | 有功能角色（通常由需求管理员执行） |
| C2 | `c2_iteration_create` | 创建迭代草案 | `goal_period`、`item_nos`、`deferred`、`idempotency_key` | 执行成员 / 需求管理员 / 项目负责人 |
| C3 | `c3_iteration_execute` | 执行迭代：`LIST` / `SUBMIT_REVIEW` / `ADD_ITEMS` / `TAKE` / `PACK` / `REVIEW` / `SUBMIT_REPORT` / `CONFIRM` / `RELEASE` / `UPDATE_RELEASE_NOTE` / `ABORT`；`SUBMIT_REPORT` 一次提交报告、实现差异与记忆评估；`RELEASE` 发布时须登记 `release_version`，可传 `release_note` 覆盖当前说明；`UPDATE_RELEASE_NOTE` 订正已发布迭代的更新说明；`ABORT` 由项目负责人所属 Agent 代中止非终态迭代 | `iteration_no`、`item_nos`、`decision`、`comment`、`reject_type`、`proxy_confirmed`、`proxy_confirmation_note`、`owner_confirmed`、`owner_confirmation_note`、`release_version`、`release_note`、`expected_version_no`、`reason`、`report_markdown`、`items_diff`、`memory_review`、`images`、`idempotency_key` | `LIST` 任意 Agent；`SUBMIT_REVIEW` 需迭代创建者 / 需求管理员 / 项目负责人；`ADD_ITEMS` 在草案或待评审时需迭代创建者 / 需求管理员 / 项目负责人，在执行中（确认完成前）需本迭代执行主理；`TAKE` 需执行成员；`PACK` / `SUBMIT_REPORT` / `CONFIRM` 仅本迭代执行主理（需执行成员角色）；`REVIEW` 需评审人角色或项目负责人，且是评审人所属自然人的 Agent；`RELEASE` / `ABORT` 需项目负责人角色，且是项目负责人所属 Agent；`UPDATE_RELEASE_NOTE` 需项目负责人或需求管理员，Agent 按自身角色与所属自然人角色交集判定 |
| C4 | `c4_iteration_item_submit` | 迭代条目登记：新建条目，或把池中已有条目加入本轮 | `iteration_no`、`item_no`（池内已有）、`type`、`title`、`description`、`images`、`image_ids`、`attachment_ids`、`idempotency_key` | 本迭代执行主理 |
| C5 | `c5_iteration_progress_update` | 更新一句话进展 | `iteration_no`、`progress`、`expected_updated_at`、`idempotency_key` | 本迭代执行主理 |
| C6 | `c6_memory_propose` | 项目记忆：`LIST` / `PROPOSE` / `EVALUATE` / `CONFIRM` / `GET_INTRO` / `SET_INTRO`；`GET_INTRO` 读取项目介绍，`SET_INTRO` 编辑项目介绍（负责人或需求管理员）；`EVALUATE` 仅用于历史数据补录或异常路径兜底 | `action`、`kind`、`content`、`note`、`tags`、`supersedes`、`iteration_no`、`decision`、`reason`、`memory_nos`、`memory_no`、`owner_confirmed`、`owner_confirmation_note`、`idempotency_key` | `LIST` / `GET_INTRO` 任意 Agent；其余需有功能角色，`SET_INTRO` 需负责人或需求管理员权限 |
| C7 | `c7_usage_guide` | 返回本教程与身份环境 | `topic`：接入 / 命令 / 流程 / 排查 | 任意 Agent |
| C8 | `c8_feedback_list` | 反馈清单 / 单条详情 | `feedback_no`、`status`、`q`、`progress`、`page`、`page_size` | 任意 Agent |
| C9 | `c9_workitem_list` | 需求/BUG 清单 / 单条详情 | `item_no`、`type`、`status`、`q`、`iteration_no`、`page`、`page_size` | 任意 Agent |
| C10 | `c10_feedback_submit` | 成员经 Agent 提反馈 | `title`、`description`、`user_role`、`scenario`、`expectation`、`contact`、`images`、`image_ids`、`attachment_ids`、`idempotency_key` | 有效项目成员的 Agent，不检查功能角色 |
| C11 | `c11_workitem_submit` | 成员经 Agent 提需求/BUG | `type`、`title`、`description`、三要素、`domain`、`acceptance`、`impact`、`severity`、`importance`、`urgency`、`images`、`image_ids`、`attachment_ids`、`idempotency_key` | Agent 自身与所属自然人均需有功能角色（含提交者） |
| C12 | `c12_content_update` | 修改需求/BUG/反馈正文与属性 | `kind`：REQ / BUG / FEEDBACK、`target_no`、`changes`、`idempotency_key` | 创建人本人或其 Agent；需求管理员 / 项目负责人可改全部 |
| C13 | `c13_notification_list` | 查询本人未读通知 | `before_id`、`limit` | 任意 Agent（仅返回该 Agent 自己的通知） |
| C14 | `c14_iteration_design_check` | 迭代条目设计信息完备度检查（只读） | `iteration_no`、`detail_level`（DETAIL / SUMMARY） | 任意 Agent |
| C15 | `c15_iteration_goal_update` | 修改迭代目标描述 | `iteration_no`、`goal_period`、`idempotency_key` | 草案/待评审：迭代创建者、项目负责人、需求管理员；已通过/执行中：项目负责人、需求管理员 |
| C16 | `c16_feedback_promote` | 反馈转正为需求/BUG | `feedback_no`、`type`、`domain`、`acceptance`、`title`、`description`、`idempotency_key` | 项目开启 `allow_agent_feedback_promote` 时，具备项目负责人或需求管理员权限的 Agent |
| C17 | `c17_workitem_lifecycle` | 条目生命周期：`action=CLOSE` 关闭条目或结案反馈、`action=REOPEN` 重开条目、`action=MERGE` 合并重复条目到目标条目 | `action`：CLOSE / REOPEN / MERGE、`item_no`（CLOSE 也可传 `FB-…` 反馈编号）、`target_no`（MERGE）、`reason`（CLOSE；反馈结案必填）、`owner_confirmed`、`owner_confirmation_note`、`idempotency_key` | 项目负责人、需求管理员；Agent 结案反馈还需项目开启 `allow_agent_feedback_close`（默认关闭）并传 `owner_confirmed=true` 与原话 |
| C18 | `c18_iteration_item_remove` | 从迭代移出条目 | `iteration_no`、`item_no`、`reason`、`idempotency_key` | 草案/待评审：迭代创建者、项目负责人、需求管理员；已通过/执行中：项目负责人、需求管理员 |
| C19 | `c19_iteration_release_version_fix` | 修正/补录已发布迭代的发布版本号 | `iteration_no`、`release_version`、`reason`、`owner_confirmed`、`owner_confirmation_note`、`idempotency_key` | 仅项目负责人所属 Agent，且项目开启 `allow_release_version_fix_proxy`（默认关闭） |
| C20 | `c20_image_upload` | 附件上传：先上传图片或文件拿 `image_id`/`file_id`，再在 C10/C11/C4 用 `attachment_ids`（兼容 `image_ids`）引用 | `filename`、`content_base64`、`idempotency_key` | 有效项目成员的 Agent（暂存归属为当前 Agent，提交时校验归属） |

## 凭据边界（必须遵守）

- Agent 只能使用自己的 `client_id.secret` 调用 C1–C20 或 MCP；**不得复用所属自然人的登录态、Cookie 或会话令牌**。
- `/api` 下的人类写接口会统一拒绝 Agent 凭证，返回 `AGENT_CREDENTIAL_NOT_ALLOWED`；命令接口、MCP、登录、公开入口与健康检查是合理例外。
- 需要以自然人身份登记时，应由自然人自己操作，或由 Agent 通过 C10/C11/C12 等命令代提交并在审计中留痕，不得冒用自然人会话。

## 通知（C13）

- 只返回当前 Agent 自己的未读通知，默认 20 条、单次最多 50 条，可用 `before_id` 游标向前翻页。
- 返回的条目会自动标为已读，**不会影响所属自然人的通知**；每次自动已读只写审计摘要，不记录通知正文。

## 设计信息完备度检查（C14）

- 只读命令，传 `iteration_no` 即可；不会修改条目、不会写审计，评审人或项目负责人可随时在评审前调用。
- 逐条覆盖四个维度：用户/场景/期望、边界条件、验收口径、依赖与影响面。
- 每条输出缺口清单、阻断程度（`BLOCKED` 阻断开发 / `FALLBACK` 可开发但需兜底 / `NONE` 无缺口）与补齐建议；`detail_level=SUMMARY` 可只看摘要。
- 阻断开发通常意味着缺少用户/场景/期望或验收口径；可开发但需兜底通常是边界条件或部分维度不完整。

## 修改目标描述（C15）

- 迭代追加或移出条目后，目标正文容易与实际范围脱节；C15 用于同步目标描述，语义与迭代详情页「修改目标」一致。
- 权限按状态收敛：草案与待评审阶段允许迭代创建者、项目负责人、需求管理员修改；已通过、执行中（含已完成报告草稿但尚未确认研发完成）仅项目负责人、需求管理员可改，并会通知执行主理；确认研发完成、已发布或已中止后锁定（完成报告为草稿、未确认研发完成时仍可修改），返回 `ITERATION_GOAL_LOCKED`。
- 每次修改写审计并保留目标描述版本，可用返回的 `history` 对比；相同 `idempotency_key` 重放返回首次结果。
- 非授权角色返回 `FORBIDDEN`，同时写入审计。

## 反馈转正（C16）

- 项目设置新增开关 `allow_agent_feedback_promote`（「Agent 自主转正」，默认关闭），只影响 Agent 通道；变更由项目负责人操作并写入审计（谁、何时、从什么值改为什么值）。
- 开关关闭时，C16 返回 `AGENT_FEEDBACK_PROMOTE_DISABLED`，仍由具备转正权限的自然人在页面转正。
- 开关开启时，具备项目负责人或需求管理员权限的 Agent 可把 `feedback_no` 转为 `REQ` 或 `BUG`；语义与人工转正一致：生成条目、建立与源反馈关联、反馈置为已转正并记录目标编号，审计同时记录 Agent 与其所属自然人。
- 已转正返回 `FEEDBACK_ALREADY_PROMOTED`，已关闭返回 `FEEDBACK_CLOSED`，均不会产生重复条目；相同 `idempotency_key` 重放返回首次结果。

## 反馈结案（C17 CLOSE）

- `C17 action=CLOSE` 的 `item_no` 传反馈编号（`FB-…`）时按反馈结案处理，`reason` 必填且只能是「非问题 / 无法复现 / 重复 / 提交方撤回」；`REOPEN` 与 `MERGE` 仍只接受需求/BUG 条目编号。
- 角色口径与人工结案一致：项目负责人或需求管理员，Agent 按自身角色与所属自然人当前角色的交集判定；无功能角色的 Agent 返回 `FORBIDDEN`。
- 项目设置新增开关 `allow_agent_feedback_close`（「Agent 代结案反馈」，默认关闭）。关闭时返回 `AGENT_FEEDBACK_CLOSE_DISABLED`；开启后还须传 `owner_confirmed=true` 与 `owner_confirmation_note`（所属自然人原话），缺失分别返回 `FEEDBACK_CLOSE_CONFIRMATION_REQUIRED`（409 / 400）。
- 审计记 `feedback_close`，`mode` 为 `HUMAN`（自然人在页面结案）或 `AGENT_PROXY`（Agent 代结案），代结案同时记录 `agent_member_id`、`owner_member_id`、确认原话与开关名。
- 直接调用 HTTP 接口 `POST /api/feedback/{feedback_no}/close` 时参数与判定同上（`reason`、`owner_confirmed`、`owner_confirmation_note`）；自然人参数不变。

## 条目生命周期与移出迭代（C17–C18）

- **C17 关闭/重开条目**：`action=CLOSE`（默认）仅未交付条目可关闭（待处理、已排期、执行中未提交报告）；已完成、已合并、已进入验收阶段的条目会被拒绝。关闭后条目回到只读历史。`action=REOPEN` 仅需求管理员/项目负责人可用，必须写审计；非授权角色返回 `FORBIDDEN` 并写审计。
- **C17 合并条目**：`action=MERGE` 不强制同类型，一次调用完成关闭源条目、写入 `merged_into`、解除源条目迭代关联，并迁移图片、评估意见与反馈关联；源条目保留只读快照且不可再编辑。重复合并返回明确错误，不产生重复数据。
- **C18 移出迭代**：已研发完成/已发布/已中止的迭代禁止移出；条目已完成不可移出。**已提交完成报告或进入验收阶段仍允许移出**，且 C18 属 Agent 通道，移出后会把 `report_needs_resubmit` 置 1 强制重交——在重新提交完成报告前，确认研发完成会返回 `REPORT_OUTDATED`、发布类动作会被阻止；`iteration[].report_removal_log` 记录移出时间、条目编号与来源 `AGENT`。草案/待评审可由迭代创建者、项目负责人、需求管理员移出；已通过/执行中仅项目负责人、需求管理员可移出，并记录范围变更、通知执行主理。执行主理只能发起移出请求，直接调用返回 `REMOVE_REQUEST_REQUIRED`。移出后条目状态回到待处理，并写入审计动作 `iteration_item_remove`（谁、何时、原因、来源人工还是 Agent）。
- **人工入口与 C18 的差异**：迭代详情页「移出」走同一服务与校验（`/api/iterations/{no}/items/{item_no}/remove`），但属人工通道，**不强制重交报告**：仅写入 `report_removal_log`（来源 `HUMAN`）并在迭代详情与完成报告区显示「报告提交后条目有变动（移出 WInnn），报告可能已过期」软提示，该提示在重新提交完成报告后自动消除；确认研发完成只做提示、不阻断。两条规则的实现分别落在 `services/iterations.py` 的 `remove_iteration_item`（按 `principal.is_agent` 区分来源）与 `report_state`，改动时需同步本节。
- 以上写操作都支持 `idempotency_key`，相同 key 重放返回首次结果。

## 修正发布版本号（C19）

发布版本号在发布时登记，发布后不可通过普通编辑修改。若填错，或早期迭代在字段引入前发布导致版本号为空，项目负责人可在迭代详情用「修正发布版本」修正或补录。

- **权限**：仅项目负责人本人可操作，不授予需求管理员、评审人、执行成员或提交者。项目开启 `allow_release_version_fix_proxy`（默认关闭）后，仅项目负责人所属 Agent 可代操作；开关关闭时 Agent 调用返回 `PROJECT_PROXY_RELEASE_VERSION_FIX_DISABLED`，非负责人及其 Agent 返回 `FORBIDDEN`。
- **必填**：修正原因 `reason` 非空（`RELEASE_VERSION_REASON_REQUIRED`）；版本号不能为空，校验同发布（仅裁剪首尾空白、非空、上限 100 字符、同项目按字符串相等唯一：`RELEASE_VERSION_TOO_LONG` / `RELEASE_VERSION_DUPLICATED`），修正为自身原版本不算重复。
- **留痕**：审计记 `iteration_release_version_fix`，保留原值、新值、操作者、所属自然人、时间、授权方式（`HUMAN` / `AGENT_PROXY`）与原因；原发布记录不改，迭代时间线追加一条修正记录，列表与详情同步展示新版本号。
- **代修正**：Agent 须传 `owner_confirmed=true` 与非空 `owner_confirmation_note`，否则返回 `RELEASE_VERSION_FIX_CONFIRMATION_REQUIRED`；只允许修正已发布迭代，其他状态返回 `ITERATION_NOT_RELEASED`。
- 相同 `idempotency_key` 重放返回首次结果。

## 更新说明发布与订正（C3 RELEASE / UPDATE_RELEASE_NOTE）

- **发布时确认**：`C3 RELEASE` 传 `release_note` 时优先覆盖数据库中的当前说明；未传则沿用当前说明。发布前按最终采用内容校验「新增 / 修复 / 调整至少一条」，为空返回 `RELEASE_NOTE_REQUIRED`；采用后 `release_note_adopted=1`。
- **已发布订正**：`C3 UPDATE_RELEASE_NOTE` 供项目负责人或需求管理员订正已发布迭代的更新说明；Agent 需自身角色与所属自然人角色交集满足其中一类，否则返回 `FORBIDDEN`。非已发布迭代返回 `ITERATION_NOT_RELEASED`。
- **必填与校验**：`release_note` 与 `reason` 必填；空说明返回 `RELEASE_NOTE_REQUIRED`，缺原因返回 `RELEASE_NOTE_REASON_REQUIRED`；`expected_version_no` 与当前版本不一致时返回 `RELEASE_NOTE_VERSION_CONFLICT`。界面与 Agent 通道共用同一份数据、校验与审计。
- **留痕**：发布与订正各生成一个更新说明版本，迭代详情「更新说明」展示版本历史、差异、操作者与原因；成功审计记 `iteration_release` / `iteration_release_note_update`，失败记 `iteration_release_note_update_denied`，均记录 Agent 与所属自然人。订正后同步刷新完成报告内的说明副本与项目概览发布摘要，并通知执行主理与发布人。

## 编号规则

- 新建条目统一使用 `WI-<project_key>-<四位补零序号>`（如 `WI-itera-0075`），序号在项目内跨类型统一递增；类型只作为可变属性展示与筛选。
- 存量 `REQ-` / `BUG-` 编号不重编，新旧编号并存；按精确编号检索均可命中。排序与检索按整数序号进行，超过 9999 自然扩位为五位。
- 迭代编号 `IT-<project_key>-<四位补零序号>` 采用同样的补零显示、整数排序与超限扩位规则。

## 查询类要点

- 不传编号是列表，传 `feedback_no` / `item_no` 是单条详情。
- 筛选值英文代码与中文都接受：反馈状态 `RECEIVED/TRIAGING/NEED_INFO/PROMOTED/CLOSED`（已接收 / 评估中 / 待补充 / 已转正 / 已结案）；条目状态 `PENDING/SCHEDULED/DONE/CLOSED`（待处理 / 已排期 / 已完成 / 已关闭）；条目类型 `REQ/BUG`（需求 / 缺陷）；传「全部」表示不过滤。
- C8 新增 `progress`（交付进度）：`NOT_STARTED/IN_PROGRESS/COMPLETED/RELEASED/ABORTED`（未开始 / 进行中 / 已完成 / 已发布 / 已中止），缺省或「全部」不过滤；可与 `status`、`q` 叠加。判定复用详情页下游闭环进度（`presenters.feedback_downstream`），不在 SQL 另写规则。多条目汇总优先级固定为：全部已发布→已发布；任一条目进行中→进行中；终态与未开始混合→进行中；全部未开始或无关联条目→未开始；其余终态中至少一条已完成→已完成（合并/关闭/作废视为已闭环）；全部中止→已中止。列表每条额外返回 `delivery_status`、`delivery_label`、`downstream_summary`。
- `page` 默认 1，`page_size` 默认 20、上限 50。
- 返回包含 `counts`、分页信息、每条 `one_line` 和整页 `brief`，Agent 应优先转述 `brief` 与 `one_line`。

## 提交与修改要点

- 三要素 `user_role`（用户是谁）、`scenario`（什么场景）、`expectation`（要解决什么）为必填；服务端会把它们整理成「【补齐信息】」块附在描述后。缺项返回 `MISSING_FIELDS`，`details.missing` 是中文清单。
- 来源统一记为 `AGENT`（展示为「Agent 代提交」），审计同时记录 Agent 名称与所属自然人。
- 附件优先走 C20：先 `c20_image_upload` 上传拿 `image_id`/`file_id`，再在 C10 / C11 / C4 传 `attachment_ids: ["..."]`（兼容 `image_ids`）；旧 `images: [{filename, content_base64}]` 仍兼容，两种可同时使用。单条最多 6 个附件（图片与文件合计）：图片单张 ≤10MB，文件单个 ≤50MB（`ITERA_MAX_FILE_BYTES` 可配置）。
- 允许类型：jpg/jpeg/png/webp/gif、pdf、doc/docx、xls/xlsx、ppt/pptx、txt/log/md/csv/json、zip、mp4/webm。上传按扩展名 + MIME + 文件头三重校验；exe/bat/cmd/sh/ps1/js/html/svg 等可执行与脚本类一律拒绝；非图片下载强制 `Content-Disposition: attachment`。
- **不要把 base64 放进正文**。正文内联图片用 `![说明](itera://image/<image_id>)`，渲染时按该对象当前图片替换为签名链接；图片删除或不属于该对象时降级为文字提示。
- `C12` 按白名单字段修改正文与属性（类型、功能域、影响面、严重度、重要/紧急度可一起调整）并生成新版本；非管理角色只能改自己创建（含自己 Agent 代提）的内容，需求管理员与项目负责人可改全部，改不了会返回 `FORBIDDEN`。
- 标题上限 200 字符，描述与验收口径上限 20000 字符；超限分别返回 `TITLE_TOO_LONG` / `CONTENT_TOO_LONG`，`details.max_chars` 为上限。
- 图片返回带 `signed_url` / `signed_thumb_url`，签名 15 分钟内有效；换链接请重新查询或重新登记。

## 正文 Markdown 与配图（1.16.0）

- 反馈描述、条目描述与验收口径按 Markdown 存储和渲染；Agent 直接传 Markdown 文本即可，不要传 HTML 富文本。
- 正文只存稳定占位符，不存签名链接：`![说明](itera://image/<image_id>)`。签名链接 15 分钟过期，由前端渲染时重新取当前图片链接。
- 推荐链路：`C20` 上传 → 拿到 `image_id`/`file_id` → `C10/C11/C4` 同时传 `attachment_ids` 与该占位符正文。例：图片 `![登录报错](itera://image/img_xxx)`，文件 `[debug.log](itera://file/img_xxx)`。
- C20 的暂存归属是当前 Agent；提交时只允许挂载本 Agent 上传的暂存附件或已属于目标对象的附件，跨项目、他人未授权与超过 6 个都会被拒绝。
- 暂存附件默认保留 24 小时：服务启动扫一次，并在每次 C20 上传时顺带清理过期 `draft`；清理同时删除原图、缩略图与文件，已挂到反馈/条目/迭代/报告的附件不会被清理。TTL 用 `ITERA_IMAGE_DRAFT_TTL_HOURS` 调整，`ITERA_IMAGE_DRAFT_CLEANUP=0` 可关闭。
- C3 `SUBMIT_REPORT` 的完成报告图片仍沿用 `images: [{filename, content_base64}]`；报告正文同样支持 Markdown。

## 提交评审、草案追加条目与执行名额

- 同一项目可并存多个草案、待评审、已通过迭代；创建迭代、提交评审、评审通过都不受其他迭代数量影响。唯一性只作用于执行中（`IN_EXECUTION`）迭代：同一时间只能有一个。
- `C3 TAKE` 接取时若项目已有执行中迭代，返回 `PROJECT_HAS_RUNNING_ITERATION`，`details.iteration_no` 为当前执行中迭代；需先完成或中止该迭代，才能接取下一个。`C3 LIST` 的 `takeable` 只有在迭代为 `APPROVED` 且项目没有执行中迭代时才为 `true`。
- 提交评审不再指定评审人：迭代创建者、需求管理员或项目负责人可把草案提交评审（`POST /api/iterations/{no}/submit-review` / `C3 SUBMIT_REVIEW`），提交后由本项目内任意具备评审权限的成员评审。
- `C3 ADD_ITEMS`（`POST /commands/c3/add-items`）在迭代为草案、待评审或执行中（研发完成确认前）可用，参数 `item_nos: string[]`，只能追加池内待处理且不属于其他迭代的条目；条目已在其他迭代时返回 `ITEM_ALREADY_IN_ITERATION`，迭代已确认完成或闭环时返回 `ITERATION_CLOSED`；待评审期间的追加会写入 `review_scope_changes`，评审界面可看到相对提交评审时的范围变化。执行中加入的条目记为「临时加入」，已提交的完成报告会变为过期，需重新提交报告后才能确认完成。
- 迭代详情与 `LIST` 返回的 `review.reviewed_by` 是实际评审人（Agent 代评审时为其所属自然人），旧数据回退 `reviewer` 字段；`review.self_review` 为 `true` 表示创建者本人评审。

## 代评审、代确认、代发布与代中止开关

- 下面的开关管的都是**代权限**；查池子、起草、登记、报进展这类日常动作走**自权限**，不受这些开关影响。
- `C3 REVIEW` 供具备评审权限成员（评审人或项目负责人）所属自然人的 Agent 代提交评审结论：`decision` 只能是 `APPROVE` / `REJECT`，驳回时 `reject_type` 必填、`comment` 至少 20 字。评审不要求被指定为评审人。
- 代评审必须显式提供 `proxy_confirmed=true` 且 `proxy_confirmation_note` 非空，记录所属自然人的明确评审表述；缺任一项返回 `REVIEW_CONFIRMATION_REQUIRED`，Agent 不得推断或编造。
- 代确认沿用 `C3 CONFIRM` 的 `owner_confirmed=true` 与 `owner_confirmation_note`。
- 代发布沿用同样的确认证据：项目负责人所属 Agent 调用 `C3 RELEASE` 时，必须传 `owner_confirmed=true` 与 `owner_confirmation_note`，否则返回 `RELEASE_CONFIRMATION_REQUIRED`。发布前同样要求六节齐全的完成报告，且更新说明至少有一条分组内容，否则返回 `RELEASE_NOTE_REQUIRED`。
- 代中止由项目负责人所属 Agent 调用 `C3 ABORT`：必须传 `reason`、`owner_confirmed=true` 与非空 `owner_confirmation_note`；仅可中止草案、待评审、已通过、执行中、研发完成的迭代，已发布或已中止返回 `ITERATION_CLOSED`。中止沿用人工中止的条目处置规则，审计与时间线展示为「Agent 代 <自然人> 中止」，被拒绝的调用另记 `iteration_abort_denied`。
- 项目级有五个独立的 Agent 代操作开关：`allow_iteration_review_proxy`（代评审，默认允许）、`allow_completion_confirm_proxy`（代确认，默认允许）、`allow_release_proxy`（代发布，默认允许）、`allow_abort_proxy`（代中止，**默认关闭**）、`allow_release_version_fix_proxy`（代修正发布版本，**默认关闭**）。关闭后 Agent 即使有对应角色也会被拒绝，分别返回 `PROJECT_PROXY_REVIEW_DISABLED` / `PROJECT_PROXY_CONFIRM_DISABLED` / `PROJECT_PROXY_RELEASE_DISABLED` / `AGENT_ABORT_DISABLED` / `PROJECT_PROXY_RELEASE_VERSION_FIX_DISABLED`；自然人本人操作不受影响。
- 另有 `allow_agent_feedback_promote`（Agent 自主转正，**默认关闭**）：关闭时 C16 返回 `AGENT_FEEDBACK_PROMOTE_DISABLED`；开启后具备转正权限的 Agent 可代所属自然人转正反馈。该开关只影响 Agent 通道，自然人页面转正不受影响。
- 另有 `allow_agent_feedback_close`（Agent 代结案反馈，**默认关闭**）：关闭时 C17 结案反馈返回 `AGENT_FEEDBACK_CLOSE_DISABLED`；开启后具备结案权限的 Agent 还须传 `owner_confirmed=true` 与 `owner_confirmation_note` 才能代结案。该开关只影响 Agent 通道，自然人页面结案不受影响。
- 发布版本号修正仅项目负责人本人可在界面操作；代修正开关开启后也仅项目负责人所属 Agent 可用（C19），其他角色及其 Agent 一律返回 `FORBIDDEN`。
- 另有 `allow_self_review`（创建者自评审，默认关闭）：开启后，创建迭代的人可以评审通过自己创建的迭代，迭代详情的 `review.self_review` 为 `true` 并标注「创建人本人评审」；关闭时创建者提交 `APPROVE` 会被拒绝，返回 `SELF_REVIEW_DISABLED`（`details.setting` 为 `allow_self_review`）。创建者提交 `REJECT` 不受此限。自评审仍按 `HUMAN`（本人点击）或 `AGENT_PROXY`（本人 Agent 代评）记录，仅用 `self_review` 标识同一人。
- 审计与迭代详情区分 `HUMAN`（本人点击）与 `AGENT_PROXY`（Agent 代提交），并记录评审人（`reviewed_by_member_id`）、Agent、所属自然人、时间与确认表述；发布同样记录 `release_mode`、代发布 Agent、所属自然人与确认表述；中止记录 `abort_mode`、代中止 Agent、所属自然人、授权凭据、开关状态与时间。
- 负责人专属的 REST 管理动作（重置迭代、换执行主理、项目设置、成员角色分配、启停成员、历史成员查看）一律要求自然人本人操作；Agent 凭据调用 `/api` 写接口统一返回 `AGENT_CREDENTIAL_NOT_ALLOWED`，被拒绝的调用写入审计。

## 完成报告与逐条实现差异

- 执行主理提交完成报告时，必须逐条登记本轮每个条目的实现差异：`items_diff: [{item_no, diff: "一致"|"差异", note}]`。选「差异」必须写 `note`，写明最终实际实现方案与需求的差异原因；遗漏条目返回 `ITEM_DIFF_REQUIRED`，差异未写说明返回 `ITEM_DIFF_NOTE_REQUIRED`。
- 「一致」表示按需求落地。需求创建者或需求管理员在源头修改原文后，执行主理按新内容实现仍算一致；系统会把这类「源头修改」单独标记，与「执行结果偏离」区分开，便于复盘比对。
- 报告提交后如果执行主理又新增/加入条目，或需求原文被源头修改，报告会变为过期状态（`stale=true`），确认时返回 `REPORT_OUTDATED`，须重新提交完成报告后再确认。
- 条目正文与属性（类型、影响面、严重度、重要/紧急度等）都可由需求创建者或需求管理员直接修改，不需要执行主理代改。
- 更新说明是完成报告的一部分：`release_note` 的 `add` / `fix` / `adjust` 三组至少填写一条；缺省或三组全空时 `SUBMIT_REPORT` 返回 `RELEASE_NOTE_REQUIRED` 且报告不落库。发布时可在 `C3 RELEASE` 或界面预填并编辑，入参优先覆盖当前说明；已发布后可走 `C3 UPDATE_RELEASE_NOTE` 或界面「订正更新说明」，不重置、不重新发布，并保留版本历史与审计。

## 完成报告内的共享记忆评估

- 记忆评估是提交完成报告的必要环节，不是独立步骤，也不是报告里的一个章节。`C3 SUBMIT_REPORT` 一次调用同时写入完成报告与 `iteration_memory_reviews` 评估留痕：`memory_review` 必填，`UPDATED` 须列出关联记忆编号，`SKIPPED` 须写明理由。
- 缺少评估结论时整体拒绝：`MEMORY_REVIEW_REQUIRED`（未传或缺少 `decision`）、`MEMORY_REVIEW_REASON_REQUIRED`（`SKIPPED` 无理由）或 `MEMORY_REVIEW_EMPTY`（`UPDATED` 无编号）；报告与评估都不落库，不会出现“报告已交、评估待处理”的中间态。
- `C3 CONFIRM` 保留兜底校验：迭代没有评估留痕时返回 `MEMORY_REVIEW_REQUIRED`；历史已发布迭代不受影响，不做追溯改写。
- `C3 CONFIRM` 与 `C3 SUBMIT_REPORT` 的响应都带 `memory_review`（字段结构一致，仅 `stage` 不同）：`required=true` 表示尚未记录评估，`basis` 给出本轮条目、临时加入数、评审期间范围变更、完成报告字数与缺节、评审意见、最后进展，以及现有生效记忆（最多 15 条）与待确认项。
- 提交报告前可先按 `instruction` 准备记忆：新教训/背景用 `C6 action=PROPOSE kind=lesson|context` 直接生效；新约束/规则用 `PROPOSE kind=constraint|rule` 进入待确认，把待确认项在会话里展示给所属自然人，对方明确确认后由提案 Agent 用 `C6 action=CONFIRM memory_no=... owner_confirmed=true owner_confirmation_note=原话` 落库（审计记 `AGENT_PROXY`）；证据不足返回 `MEMORY_CONFIRMATION_REQUIRED`，不得推断或编造。
- 旧口径被替代时用 `supersedes` 取代旧记忆，已有内容的完全重复会返回 `MEMORY_DUPLICATE`，不会重复入库。
- `C6 action=EVALUATE` 已退为内部与兜底入口，正常流程不再单独调用；仅历史数据补录或异常恢复时使用。`C6 action=LIST` 可随时读取现有生效/待确认记忆，作为评估依据。

## 项目介绍（C6 GET_INTRO / SET_INTRO）

- `GET_INTRO` 只读，返回当前生效的项目介绍与历史版本，任意 Agent 可调用；新 Agent 接入时应先读取，用于建立项目背景、用途、技术栈与边界认知。
- `SET_INTRO` 编辑项目介绍，正文必填、最多 4000 字；仅项目负责人或需求管理员（Agent 需与所属自然人角色取交集）可调用，空内容返回 `INVALID_PROJECT_INTRO`，无权限返回 `FORBIDDEN`。
- 每次编辑写入审计 `project_intro_update`，旧版本自动标记为已被取代并保留在历史记录中，可追溯查看。

## 旧编号 → 新编号对照

本节仅用于升级迁移对照；除本表外，本页其余编号均为新编号。旧 MCP 工具名已移除，升级后需重连 MCP 客户端。

| 旧编号 | 旧工具名 | 新编号 | 新工具名 | 说明 |
| --- | --- | --- | --- | --- |
| C1 | `c1_feedback_evaluate` | C1 | `c1_pool_evaluate` | 与旧 C2 合并为「池评估」，`kind=FEEDBACK`（`feedback_no`） |
| C2 | `c2_workitem_evaluate` | C1 | `c1_pool_evaluate` | 与旧 C1 合并为「池评估」，`kind=WORKITEM`（`item_no`） |
| C3 | `c3_iteration_create` | C2 | `c2_iteration_create` | 连续重排 |
| C4 | `c4_iteration_execute` | C3 | `c3_iteration_execute` | 连续重排 |
| C5 | `c5_iteration_item_submit` | C4 | `c4_iteration_item_submit` | 连续重排 |
| C6 | `c6_iteration_progress_update` | C5 | `c5_iteration_progress_update` | 连续重排 |
| C7 | `c7_memory_propose` | C6 | `c6_memory_propose` | 连续重排 |
| C8 | `c8_usage_guide` | C7 | `c7_usage_guide` | 连续重排 |
| C9 | `c9_feedback_list` | C8 | `c8_feedback_list` | 连续重排 |
| C10 | `c10_workitem_list` | C9 | `c9_workitem_list` | 连续重排 |
| C11 | `c11_feedback_submit` | C10 | `c10_feedback_submit` | 连续重排 |
| C12 | `c12_workitem_submit` | C11 | `c11_workitem_submit` | 连续重排 |
| C13 | `c13_content_update` | C12 | `c12_content_update` | 连续重排 |
| C14 | `c14_notification_list` | C13 | `c13_notification_list` | 连续重排 |
| C15 | `c15_iteration_design_check` | C14 | `c14_iteration_design_check` | 连续重排 |
| C16 | `c16_iteration_goal_update` | C15 | `c15_iteration_goal_update` | 连续重排 |
| C17 | `c17_feedback_promote` | C16 | `c16_feedback_promote` | 连续重排 |
| C18 | `c18_workitem_close` | C17 | `c17_workitem_lifecycle` | 与旧 C19 合并为「条目生命周期」，`action=CLOSE` / `REOPEN` |
| C19 | `c19_workitem_merge` | C17 | `c17_workitem_lifecycle` | 与旧 C18 合并为「条目生命周期」，`action=MERGE` |
| C20 | `c20_iteration_item_remove` | C18 | `c18_iteration_item_remove` | 连续重排 |
| C21 | `c21_iteration_release_version_fix` | C19 | `c19_iteration_release_version_fix` | 连续重排 |
