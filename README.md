# itera · 智能迭代系统

一个部署在服务器上的迭代管理工具：归拢问题反馈、评估转正、组成迭代、评审、由 Agent 接取执行，并在迭代内继续登记条目，最终完成、发布与闭环。系统不关联代码仓库，不涉及代码分支与权限；客户不登录系统，只通过公开反馈入口提交问题。

当前公开版本：**1.15.0**（2026-12-09），镜像 `ljz89922771/itera:1.15.0`，同时提供 `:latest`。1.15.0 为破坏性变更：MCP 命令由 21 条收敛为 19 条（C1–C19），旧 MCP 工具名全部失效，升级后必须重连 MCP 客户端；仅合并两组命令——池评估 C1（`kind=FEEDBACK` / `kind=WORKITEM`）与条目生命周期 C17（`action=CLOSE` / `REOPEN` / `MERGE`），其余命令连续重排编号。App 版本 1.15.0、Agent 文档版本 2.0.0、MCP 适配层 2.0.0，并同步更新文档、教程、前端与使用教程命令（C7）。1.14.1 修复：反馈详情抽屉右上角 × 关闭按钮误触发「结案反馈」弹窗（结案动作改用独立标记 `data-close-feedback`，不再与通用 `data-close` 冲突，并补回归测试）。新增：反馈列表在状态 tab 之外提供「交付进度」筛选（全部 / 未开始 / 进行中 / 已完成 / 已发布 / 已中止），列表接口与 C8 查询命令同口径复用下游闭环计算结果，支持与状态 tab、关键字叠加，多条目按固定优先级汇总；只读角色仍按原规则裁剪内部字段，不泄露成员姓名与内部备注。调整：反馈详情顶部状态徽标组合展示池状态与下游摘要（如「已转正 · 已发布 1.9.0」），原「已转正：条目」徽标改为「转正条目：条目」，不改反馈状态机与数据库。1.14.0 新增：反馈列表与详情沿「反馈→关联条目→迭代→发布」展示下游闭环进度，列表单行摘要与多条目汇总计数，详情提供提交→评估→转正→进入迭代→开发完成→发布完整时间线并可跳转条目/迭代，覆盖条目关闭/合并/移出迭代/迭代中止/历史数据缺失边界，只读角色仅见进度摘要不含内部备注与成员姓名；发布版本号改为仅记录字段，移除三段格式限制（仅裁剪首尾空白、非空、上限 100 字符，同项目内按字符串相等唯一，`1.13.01` 与 `1.13.1`、`v1.13.1` 与 `1.13.1` 可共存），前端不再无条件加 v 前缀，C19 示例与错误文案同步中性化，历史三段数据无需迁移。1.13.1 为界面位置调整补丁：迭代详情页「订正更新说明」入口从页面头部操作区移至「更新说明」子 tab 内，与说明正文和版本历史同区，功能与接口不变。1.13.0 新增：发布迭代时界面与 `C3 RELEASE` 读取并展示当前更新说明，允许现场编辑；`release_note` 入参优先覆盖库中说明、未传则沿用，新增/修复/调整三组校验针对最终采用内容生效，采用后标记 `release_note_adopted=1`。已发布迭代新增更新说明合规订正：界面与 `C3 UPDATE_RELEASE_NOTE` 双通道共用同一份数据、校验与审计，保留版本历史，权限收敛到项目负责人/需求管理员（Agent 按自身角色与所属自然人角色交集），成功与失败均记录 Agent 与所属自然人；订正后同步刷新完成报告内的说明副本与项目概览发布摘要，无需重置或重新发布。1.12.0 新增：迭代列表按状态优先级排序，活跃态（草案/待评审/已通过/执行中/研发完成）整体排在已发布、已中止之前；操作手册恢复为四个子 tab（接入教程 → 使用教程 → 命令清单 → 故障排除），命令清单内嵌于使用教程与故障排除之间、接入教程保持独立，移除侧栏独立入口并兼容旧地址与旧锚点；迭代详情页拆为六个子 tab（迭代概览/迭代条目/完成报告/共享记忆评估/更新说明/目标描述变更），概览内卡片按状态机顺序排列并修正发布卡片位置，同时移除页面顶部重复的迭代说明、说明仅在概览 tab 内展示；成员管理页拆为三个子 tab（自然人成员/Agent 成员/历史成员，历史成员仅项目负责人可见且不请求接口）；项目记忆页拆为三个子 tab（记忆条目/项目概览/项目介绍），项目介绍当前版与历史版本从列表与计数中排除，筛选翻页不再触发概览重算，归档项目隐藏全部写入口且与后端拒绝口径一致；C3 迭代查询支持按 iteration_no 或 status=RELEASED 回读已发布迭代，并补齐 release_version、release_note、发布人/时间/方式等字段；系统设置页与上述页面统一为「内容区卡片外左上角」子 tab 风格（含 hash 停留、窄屏横向滚动与键盘可访问）；迭代目标描述（C15）在完成报告为草稿、尚未确认研发完成时仍可修改，确认研发完成、已发布或已中止后锁定。1.11.0 新增：项目负责人可把自己的 project_admin 授予名下 Agent（仍受「自身角色 ∩ 所属自然人当前角色」约束，所属人失权或 Agent 停用即时失效），负责人专属 REST 管理动作一律要求自然人本人操作并留拒绝审计；项目记忆新增「项目介绍」及 C6 `GET_INTRO` / `SET_INTRO` 查询与编辑命令（保留历史版本与审计）；使用教程中的命令清单独立成「命令清单」子页并兼容旧锚点重定向；修复顶栏用户菜单无法关闭；角色说明按代码实际校验重新对齐；迭代状态标签配色分层（明暗主题、对比度与色盲友好，保留图符与文案）；迭代列表目标描述固定单行并支持「…详情」弹窗；更新说明为空时拒绝确认与发布（`RELEASE_NOTE_REQUIRED`），防止空更新说明再次发布。1.10.0 新增迭代详情与列表的发布版本展示，以及 C19 发布版本号带审计修正（仅项目负责人本人，或项目开关开启后其所属 Agent；原因必填、格式与同项目唯一性校验同发布、允许历史空值补录），版本号结构化写入并在详情、列表与时间线一致展示。1.9.0 新增 Agent 反馈转正命令 C16（项目开关 `allow_agent_feedback_promote`，默认关闭）、条目关闭/合并/移出迭代命令 C17–C18、自助修改密码与失败锁定、DONE/CLOSED 条目只读锁定、版本历史快照结构化展示；条目编号统一为 `WI-<project_key>-<四位补零序号>`（存量 `REQ-`/`BUG-` 编号不重编，新旧并存）；按 REQ-itera-0074 彻底移除 C3 COMPLETE 废弃入口。1.8.0 将迭代列表改为按状态分 tab（全部 / 草案 / 待评审 / 已通过 / 执行中 / 研发完成 / 已发布 / 已中止），每个 tab 内按实际研发时间倒序，编号仅作标识不参与排序；列表卡片与迭代详情补充研发完成时间、发布时间，已中止展示中止时间。发布迭代时必须登记发布版本号（当时限定为三段数字格式，1.14.0 起改为仅记录、不限格式），同一项目内不可重复、发布后普通编辑不可修改（确需修正或补录历史空值走 C19 带审计修正），随发布记录持久化并展示在详情、列表与时间线，填写与变更写入审计。1.7.0 修复状态变更后页面未即时刷新的问题：提交评审、接取、评审、确认研发完成、发布、重置、更换主理、阶段切换、进展更新、追加/移出条目与中止等写操作在接口返回前提交，页面无需手动刷新即可看到最新状态；新增 `C3 ABORT`，项目负责人所属 Agent 可在项目开关 `allow_abort_proxy`（默认关闭）开启且本人明确授权后代为中止非终态迭代，审计记录原因、操作者、所属自然人、授权凭据、时间与开关状态。1.6.1 将 `C3 SUBMIT_REPORT` 的完成报告与记忆评估合并为同一次原子提交：`memory_review` 必填，缺少时返回 `MEMORY_REVIEW_REQUIRED`，报告不落库；`C6 EVALUATE` 仅作历史补录与异常兜底。1.6.0 重构角色模型：取消 observer 观察者，新增「提交者」角色，项目成员无功能角色即只读（反馈仍可提交）；统一反馈与需求/BUG 的提交权限边界，收敛无功能角色成员的前端写操作入口，并在人员页提供服务端批量分配「提交者」的降级引导。同时保留 1.5.0 的 `C14` 设计完备度检查、`C15` 迭代目标修改，以及更早的超管初始化与重置、研发完成单次确认、`C3 RELEASE` 代发布、`C12` 内容修改与版本回退、`C13` 未读通知查询、成员进出流水与全站统一分页。部署说明见 [deployment-docker.md](docs/deployment-docker.md)，飞牛 fnOS 专用步骤见 [fnos-deploy.md](docs/fnos-deploy.md)。

## 技术选型

- 后端：Python 3.11+ / FastAPI + Uvicorn
- 存储：SQLite 单文件（WAL 模式），无需额外中间件
- 前端：原生 HTML / CSS / JavaScript 单页应用，无需构建
- Agent 接入：HTTP 内核 + MCP 薄适配层（MCP Python SDK）

选择理由：部署只需一个容器或 Python 进程；SQLite 单机可跑、可直接备份；依赖少，维护与排障成本低。

## 目录结构

```
.
├── run.py                      # 启动入口
├── seed_demo.py                # 初始化演示数据
├── reset_admin_password.py     # 忘记超管密码时重置为默认值
├── demo_flow.py                # 完整链路演示脚本
├── requirements.txt
├── docker-compose.yml          # 单机 / 测试环境（宿主机 8080 → 容器 8000）
├── docker-compose.prod.yml     # NAS 生产部署模板（Docker Hub 镜像、数据卷、健康检查）
├── Dockerfile                  # 单容器镜像：内核 + 前端 + 远程 /mcp 端点
├── docker/
│   └── entrypoint.sh           # 容器入口：建目录、按需初始化演示数据、拉起 uvicorn
├── backend/app/
│   ├── main.py                 # FastAPI 应用、静态资源、错误处理
│   ├── config.py               # 路径、环境变量与版本号
│   ├── schema.sql              # SQLite 表结构
│   ├── auth.py                 # 会话 / Agent 凭据 / 权限收口
│   ├── constants.py            # 状态、角色、命令中文名
│   ├── presenters.py           # 对外数据形状与可用操作
│   ├── store.py                # 查询、审计、通知、提醒扫描
│   ├── mcp_remote.py           # 远程 Streamable HTTP MCP 端点
│   ├── services/
│   │   ├── pools.py            # 两级池、评估、转正、结案
│   │   ├── iterations.py       # 迭代状态机、评审、执行、确认、发布
│   │   ├── memory.py           # 项目记忆分权生效、取代、概览快照派生
│   │   ├── versions.py         # 需求/BUG/反馈正文版本、回退与保留策略
│   │   ├── images.py           # 截图存储、缩略图与签名链接
│   │   ├── projects_admin.py   # 项目、成员进出与执行主理处置
│   │   ├── system.py           # 账号、组织单位与系统日志
│   │   └── agent_docs.py       # Agent 文档同源生成与下载包
│   └── routers/
│       ├── core.py             # 登录、项目、成员、设置、审计、通知
│       ├── pools.py            # 反馈与需求/BUG 池接口
│       ├── iterations.py       # 迭代接口
│       ├── memory.py           # 项目记忆与进度概览接口
│       ├── images.py           # 图片上传、访问与缩略图
│       ├── system.py           # 系统管理接口
│       ├── commands.py         # C1–C19 Agent 命令
│       └── public.py           # 公开反馈页、Agent 文档与下载
├── frontend/
│   ├── index.html              # 管理端 SPA
│   ├── public-feedback.html    # 公开反馈页
│   └── assets/app.{css,js}     # 页面与交互（含全站统一分页控件）
├── mcp_adapter/
│   ├── server.py               # MCP 薄适配层（十九个工具，stdio 与远程共用）
│   ├── selftest.py             # stdio 自测
│   ├── mcp_config.example.json # 云端接入配置模板（推荐）
│   ├── mcp_config.local.example.json  # stdio 模式配置模板
│   └── requirements.txt
├── docs/
│   ├── deployment-docker.md                    # Docker 部署与升级（NAS 通用）
│   ├── fnos-deploy.md                          # 飞牛 fnOS 部署（拉取、反代、备份升级）
│   ├── iteration-completion-report-example.md  # 六节骨架示例报告
│   ├── agent-onboarding.md                     # 接入教程（页面同源可下载）
│   ├── agent-usage.md                          # 使用教程（按场景组织）
│   ├── agent-commands.md                       # 命令清单与旧→新编号 / 工具名对照
│   └── agent-troubleshooting.md                # 故障排查（拒绝码按场景归类）
├── tests/                      # pytest 回归测试
└── storage/                    # 运行时生成：itera.db、uploads/、凭据与图片签名密钥
```

## 环境要求

- Docker 20.10 及以上（推荐），或 Python 3.11 及以上
- Windows / Linux / macOS 均可；命令示例以 shell 为主，Windows 下使用等价命令

## 安装与启动

### 方式一：Docker（推荐）

```bash
docker run -d --name itera \
  -p 8080:8000 \
  -v itera-data:/data \
  -e ITERA_PUBLIC_URL=http://<服务器地址>:8080 \
  -e ITERA_SEED_DEMO=1 \
  ljz89922771/itera:1.15.0
```

或用仓库内的 compose 文件：

```bash
docker compose pull
docker compose up -d
```

浏览器打开 `http://<服务器地址>:8080`。直接 `docker run` 时数据保存在 `itera-data` 卷中；仓库内 compose 默认绑定 `./data` 目录，两种方式都不会因删除容器而丢失数据。生产部署与数据卷配置见 [deployment-docker.md](docs/deployment-docker.md)。

### 方式二：源码运行

```bash
# 1. 创建并激活虚拟环境
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\Activate.ps1

# 2. 安装依赖
pip install -r requirements.txt

# 3. 初始化演示数据（只需一次）
python seed_demo.py

# 4. 启动
python run.py
```

打开 <http://127.0.0.1:8000>。

如需让局域网或其它机器访问：

```bash
ITERA_HOST=0.0.0.0 ITERA_PORT=8000 python run.py
```

### 环境变量

| 变量 | 默认值 | 说明 |
| --- | --- | --- |
| `ITERA_HOST` | `127.0.0.1` | 监听地址 |
| `ITERA_PORT` | `8000` | 监听端口 |
| `ITERA_HTTP_PORT` | `8080` | `docker-compose.yml` 的宿主机映射端口（不设置时用 compose 默认值，应用本身不读取） |
| `ITERA_DATA_DIR` | `<项目根>/storage` | 数据目录 |
| `ITERA_DB_PATH` | `<数据目录>/itera.db` | SQLite 文件 |
| `ITERA_UPLOAD_DIR` | `<数据目录>/uploads` | 截图存储目录 |
| `ITERA_IMAGE_SIGNING_KEY_PATH` | `<数据目录>/.image-signing-key` | 图片签名密钥文件 |
| `ITERA_PUBLIC_URL` | 源码运行 `http://127.0.0.1:8000`；compose 为 `http://localhost:8080`（生产模板必须显式填写） | 对外访问基址，用于生成签名图片链接；生产环境必须设为实际域名，未配置或为 localhost 时启动会告警 |
| `ITERA_INTERNAL_URL` | 空 | 远程 MCP 转发到自身内核实用的地址，容器内一般为 `http://127.0.0.1:8000` |
| `ITERA_SEED_DEMO` | 容器默认 `1` | 容器启动时数据库不存在则自动写入演示数据；生产环境设为 `0` |
| `ITERA_MAX_IMAGES` | `6` | 单条反馈/条目最多图片数（单张不超过 10MB） |
| `ITERA_IMAGE_THUMB_EDGE` | `1600` | 缩略图长边像素上限，体积控制在 300KB 以内 |
| `ITERA_SESSION_TTL_HOURS` | `12` | 登录会话有效期 |

所有路径都由代码位置推导，仓库整体改名或迁移目录后无需修改配置。

## 从 Docker Hub 获取镜像

镜像仓库为 `ljz89922771/itera`，当前发布标签为 `1.15.0`，同时提供 `latest`。`latest` 始终跟随最新发布标签；生产环境建议固定版本号，避免自动升级带来意外变更。

**支持架构**：经本地 `docker image inspect` 核实，`1.15.0` 与 `latest` 均为 `linux/amd64`；当前以 `linux/amd64` 为主构建，其它架构（如 `linux/arm64`）支持待确认。ARM 设备（含部分飞牛 fnOS 机型）不能直接运行，处理方式见 [fnos-deploy.md](docs/fnos-deploy.md) 第 7 节。

**最短启动**：

```bash
docker pull ljz89922771/itera:1.15.0
docker run -d --name itera --restart unless-stopped \
  -p 8080:8000 \
  -v itera-data:/data \
  -e ITERA_PUBLIC_URL=http://<服务器地址>:8080 \
  -e ITERA_SEED_DEMO=1 \
  ljz89922771/itera:1.15.0
```

端口、数据卷与环境变量与仓库内 [docker-compose.yml](docker-compose.yml) 和 [Dockerfile](Dockerfile) 保持一致：容器内监听 `8000`，数据目录为 `/data`；生产环境请把 `ITERA_SEED_DEMO` 设为 `0`。

**用 compose 拉取镜像**：

```bash
docker compose -f docker-compose.prod.yml pull
docker compose -f docker-compose.prod.yml up -d
```

生产模板见 [docker-compose.prod.yml](docker-compose.prod.yml)，首次使用前按文件内注释修改 `CHANGE_ME` 与数据卷路径。

镜像内已包含 `LICENSE`（Apache-2.0）。从 1.14.x 升级到 1.15.0 是命令编号的破坏性变更：MCP 命令由 21 条收敛为 19 条，旧工具名全部失效，升级后必须重连 MCP 客户端并重新拉取工具清单。旧编号 → 新编号、旧工具名 → 新工具名的对照见 [agent-commands.md 对照表](docs/agent-commands.md#旧编号--新编号对照)。

## 初始账号与演示数据

首次启动（数据库里还没有超管）会自动创建系统超管 `admin` / `admin123`，显示名固定为「超管」。初始化只执行一次，之后在「系统管理 → 账号」里修改的密码保存在数据库中，重启或重新部署都不会被覆盖。

忘记超管密码时，SSH 登录部署机执行（容器名按实际部署调整）：

```bash
docker exec itera python /app/reset_admin_password.py
```

命令只把超管密码重置回 `admin123` 并让其现有会话失效，不改账号、项目与业务数据。

`seed_demo.py` 会创建项目 `DEMO`（演示项目 · 客户服务平台）。演示库中的 `admin` 账号在首次启动后即为超管，密码为 `admin123`；其余演示账号密码为 `itera123`：

| 用户名 | 姓名 | 角色 | 密码 |
| --- | --- | --- | --- |
| `admin` | 张明 | 超管 + 项目管理员 | `admin123` |
| `reviewer` | 李静 | 评审人 | `itera123` |
| `dev` | 王涛 | 执行成员 | `itera123` |
| `qa` | 陈可 | 需求管理员 | `itera123` |

同时创建：

- 8 条问题反馈（其中 2 条已转正、1 条待补充）
- 11 条需求/BUG 池条目（9 条直接录入 + 2 条由反馈转正生成，含 2 条信息不足）
- 5 条项目记忆（1 条背景、2 条教训其中 1 条已被取代、1 条待确认约束、1 条待确认规则）
- 1 份项目进度概览（人工三项已填写）
- 1 个绑定演示执行成员的 Agent「研发 Agent」
- Agent 凭据：`client_id = agt_demo001`，`token = agt_demo001.itera-demo-secret`
  （同时写入数据目录下的 `demo-agent-token.txt`）

公开反馈入口：`http://<访问地址>/f/DEMO`（也可在「项目配置 → 公开反馈」页复制；旧路径 `/feedback/DEMO` 仍可访问）。

### 重置演示数据

```bash
rm -f storage/itera.db
rm -rf storage/uploads
python seed_demo.py
```

## 完整链路演示

保持后端运行，另开一个终端：

```powershell
python demo_flow.py
```

脚本会依次演示并打印每一步结果：

1. 客户通过公开反馈入口提交问题
2. Agent `C1` 池评估（反馈池）
3. 需求管理员转正为 BUG 池条目
4. Agent `C2` 创建迭代草案（含未入选说明）
5. 提交评审（无需指定评审人，由具备评审权限的成员评审）
6. 评审通过
7. Agent `C6` 沉淀教训（提交即生效）
8. Agent `C6` 提交规则（待确认），项目负责人确认后生效
9. Agent `C3` 接取迭代，取得任务包、生效记忆与进度概览
10. Agent `C4` 登记条目：新建条目，或传 `item_no` 把池中已有条目加入本轮（执行中加入记为临时加入）
11. Agent `C5` 更新一句话进展
12. 执行主理（或其 Agent）用 `C3 SUBMIT_REPORT` 一次提交完整 Markdown 完成报告、逐条实现差异、更新说明草稿与记忆评估结论（不改状态；缺少评估结论会被拒绝且报告不落库）
13. 责任主理在界面确认研发完成，或其 Agent 在所属自然人明确确认后用 `C3 CONFIRM` 代确认——这是全流程唯一一次状态变更，报告定稿、迭代进入待发布
14. 项目管理员发布（本人操作，或在负责人明确确认后由 Agent 代发布），迭代闭环
15. 项目管理员追加一次报告修订（原文保留，追加修订记录）
16. 校验项目当前无执行中迭代，概览已随发布刷新

所有 Agent 写命令都要求 `idempotency_key`；重复提交同一把钥匙会返回第一次的结果。

## 成员在界面上的主要操作

- **问题反馈池**：筛选、查看详情与截图、写评估、迁移状态、转正、结案（转正与结案均由有权限成员一人拍板并记录操作人）。状态 tab 之外提供「交付进度」筛选（全部 / 未开始 / 进行中 / 已完成 / 已发布 / 已中止），可与状态、关键字叠加；多条目按固定优先级汇总：全部已发布 → 任一进行中 → 部分完成 → 全部未开始 → 至少一条已完成 → 已中止。
- **需求/BUG 池**：查看象限与优先级、编辑、写评估、标记重复并合并反馈、关闭条目。
- **迭代**：人工创建草案（至少 1 条）、草案与待评审阶段追加池内条目（待评审期间追加会记录范围变更痕迹）、提交评审（不指定评审人，任意具备评审权限的成员可评审）、评审通过/驳回（本人操作，或评审人所属自然人在会话中明确确认后由 Agent 代评审）、Agent 或成员接取、阶段切换、查看任务包、提交完成报告、确认研发完成（唯一状态变更入口）、发布（本人或负责人明确确认后由 Agent 代发布）、中止。
- **迭代详情**：查看计划内与临时加入条目、逐条实现差异、一句话进展、Markdown 完成报告（渲染 + 下载原文 + 追加修订）、更新说明（一键复制纯文本、版本历史；已发布可由负责人/需求管理员订正）。迭代列表标识是否已附报告。
- **迭代反馈页**：成员在迭代执行中手动登记条目（独立入口，不经过 C4）。
- **项目记忆**：三个子 tab——记忆条目（筛选、新建记忆、负责人确认/驳回待确认提案）、项目概览（自动派生快照 + 三项人工字段）、项目介绍（单例背景记忆，含独立历史版本）；侧栏徽标显示待确认数量。
- **成员管理**（独立侧栏页）：自然人成员与角色、签发/轮换/停用 Agent 凭据、查看名下 Agent 正在执行的迭代、历史成员进出流水。
- **项目配置**（独立侧栏页）：基础配置（项目信息、访问模式、Agent 代操作与创建者自评审开关）、公开反馈（入口链接与签名密钥）、操作日志、危险操作（归档/恢复）四个子页签。
- **系统管理**（系统管理员可见）：账号与组织单位、项目新增与归档恢复、负责人指派、成员派遣与移出、执行主理缺失处置、系统日志；账号删除与归档项目彻底删除仅超级管理员可操作。
- **操作手册**：侧栏「操作手册」是统一入口，用页签切换「接入教程 / 使用教程 / 命令清单 / 故障排除」四个子 tab；四个子 tab 各自独立成文、各自可下载 Markdown。

### 新建项目

项目由系统管理员在「系统管理 → 项目管理」创建，并必须指定一位项目负责人；负责人默认获得项目管理员角色，参与成员派遣时不带角色，由负责人后续分配。

- 填写项目名称（不超过 60 字）与项目标识（2-32 位小写字母、数字或连字符，全系统唯一，创建后不可修改；重复返回 `PROJECT_KEY_TAKEN`）。
- 系统自动生成公开反馈页 `http://<地址>/f/<项目标识>`，并写入默认设置：负责人为该项目的项目管理员、策略版本 v1、访问模式为关闭。
- 创建后由负责人分配角色、签发 Agent 凭据，并从零走通「提交反馈 → 转正 → 建迭代」。演示项目 `DEMO` 不受影响。

| 接口 | 说明 |
| --- | --- |
| `POST /api/projects` | 新建项目，`{name, project_key, owner_account_id, participant_account_ids}`；仅系统管理员可调用 |
| `GET /api/projects/{project_key}/agent-executions` | 负责人查看名下所有 Agent 正在执行的迭代（管理员可见全部） |

### 项目配置与评审

「项目配置 → 基础配置」包含六个相互独立的开关：

- `allow_iteration_review_proxy`（Agent 代评审，默认允许）：开启后，评审人所属自然人在会话中明确确认，Agent 可用 `C3 REVIEW` 代提交评审结论（`APPROVE` / `REJECT`）。当评审需要完全独立、或团队要求评审必须本人操作时关闭。
- `allow_completion_confirm_proxy`（Agent 代确认，默认允许）：开启后，责任主理所属自然人在会话中明确确认，Agent 可用 `C3 CONFIRM` 代确认研发完成。确认前须已有六节齐全的完成报告；当验收必须本人逐项确认、或合规要求本人留痕时关闭。
- `allow_release_proxy`（Agent 代发布，默认允许）：开启后，项目负责人在会话中明确确认可以发布，其 Agent 可用 `C3 RELEASE` 代发布研发完成的迭代。当发布必须由负责人本人点击时关闭。
- `allow_abort_proxy`（Agent 代中止，默认不允许）：开启后，项目负责人在会话中明确授权，其 Agent 可用 `C3 ABORT` 代为中止草案、待评审、已通过、执行中或研发完成的迭代；已发布与已中止不可再中止。当应急处置必须由负责人本人操作时保持关闭。
- `allow_release_version_fix_proxy`（Agent 代修正发布版本，默认不允许）：开启后，项目负责人在会话中明确确认，其 Agent 可用 `C19` 代修正/补录已发布迭代的发布版本号；修正须填写原因并保留原值、新值、操作者、所属自然人与授权方式。
- `allow_self_review`（创建者自评审，默认不允许）：开启后，创建迭代的人可以评审通过自己创建的迭代，评审记录会标注为创建人本人评审；适合一人公司/个人开发者。团队需要独立评审把关时保持关闭。关闭时创建者提交 `APPROVE` 返回 `SELF_REVIEW_DISABLED`，提交 `REJECT` 不受限。

五个 Agent 代操作开关关闭时只限制 Agent 代操作，自然人本人界面操作不受影响。Agent 被项目配置拒绝时返回 `PROJECT_PROXY_REVIEW_DISABLED` / `PROJECT_PROXY_CONFIRM_DISABLED` / `PROJECT_PROXY_RELEASE_DISABLED` / `AGENT_ABORT_DISABLED` / `PROJECT_PROXY_RELEASE_VERSION_FIX_DISABLED`，与「权限不足」区分。`allow_self_review` 关闭时，迭代创建者本人评审通过自己创建的迭代会返回 `SELF_REVIEW_DISABLED`（`details.setting` 为 `allow_self_review`）。开关变更写入项目审计，记录操作人、时间、开关名、旧值与新值。

评审、确认、发布与中止都区分来源：自然人本人点击记为 `HUMAN`；Agent 代提交记为 `AGENT_PROXY`，并记录 Agent、所属自然人、时间与确认表述。实际评审人写入 `reviewed_by_member_id`（Agent 代评审记所属自然人），评审记录额外用 `self_review` 标识评审人是否为迭代创建人本人，与 `HUMAN` / `AGENT_PROXY` 并存。代评审须显式传 `proxy_confirmed=true` 且 `proxy_confirmation_note` 非空，否则返回 `REVIEW_CONFIRMATION_REQUIRED`；代发布须显式传 `owner_confirmed=true` 且 `owner_confirmation_note` 非空，否则返回 `RELEASE_CONFIRMATION_REQUIRED`，Agent 不得推断或编造。代中止同样须传 `owner_confirmed=true` 与非空 `owner_confirmation_note`，并填写中止原因；审计与时间线展示为「Agent 代 <自然人> 中止」，被拒绝的调用另记 `iteration_abort_denied`。

### 成员、账号与项目治理

- 自然人账号由系统管理员创建；成员派遣与移出仅系统管理员可操作，项目负责人只负责本项目内的角色分配与停用/启用。
- 角色包括项目负责人（项目管理员）、需求管理员、评审人、执行成员、提交者；项目负责人可把自己的负责人角色（`project_admin`）授予名下 Agent，其余角色按原规则授予，且不得超过其所属自然人的当前角色。项目成员没有功能角色时只读（反馈仍可提交）。角色分配弹窗会为每个角色附一句话权限说明。
- 停用与移出是两种独立操作：项目内停用后成员仍在列表中、保留角色，但无法访问该项目或执行项目命令，可随时启用；移出后成员完全退出项目、不再出现在成员列表，名下 Agent 凭据同步失效，历史署名与审计保留。账号级停用由系统管理员操作，被停用账号无法登录。
- 每次「进入 → 退出」都会写入成员进出流水，「成员管理 → 历史成员」可查看移出时的身份、角色与名下 Agent 快照，仅项目负责人及以上可见。
- 超管与子管理员负责系统级人事与项目分配，不参与项目内角色与内容；子管理员不能删除账号、不能分配或移除子管理员身份，超管账号对所有子管理员不可操作。
- 删除账号不可恢复：名下 Agent 一并删除，其负责的项目由超管接管；历史字段显示为「原名称（已删除）」，不可点击。若其 Agent 正在执行迭代，迭代标记为「执行主理已缺失」，由系统管理员指派本项目内具备执行权限的新主理或中止，两种操作均写入审计。
- 项目归档后整体只读：公开反馈页、提交接口与签名图片链接返回 410，Agent 命令与所有写操作返回 `PROJECT_ARCHIVED`；数据、成员关系与上传文件全部保留，可随时恢复。归档与恢复仅系统管理员可操作，均需二次确认并写入审计。

### 列表分页

所有列表视图统一服务端分页：每页默认 20 条、上限 100 条；筛选条件变化时回到第 1 页，翻页保留筛选状态。分页条固定位于表格下方，左侧计数、右侧翻页按钮。选择器类长列表只提供搜索，不做分页。

### 规模约束

- 不设条目数量上下限，条目规模由人与 Agent 自行判断；系统不代裁条目。
- 人工创建迭代时选择条目至少 1 条（输入完整性要求），提交评审不再校验条目数。

## Agent 接入

界面「操作手册」页（`#/manual/usage`）是统一入口，用页签切换四份独立文档（四个子 tab），页面与下载同源：

- [接入教程](docs/agent-onboarding.md)：凭证获取、云端/本地两种接入方式（云端推荐、本地可选）、连通性验证与下载校验。
- [使用教程](docs/agent-usage.md)：按「我要做什么」组织的场景教程与对话示范。
- [命令清单](docs/agent-commands.md)：C1–C19 命令、参数与典型流程，并附「旧编号 → 新编号 / 旧工具名 → 新工具名」对照表（升级排查用）。
- [故障排查](docs/agent-troubleshooting.md)：接入失败自查与拒绝码按权限/状态/参数/归档/图片分类。

页面与文档中的地址、凭证均为占位符。接上后调用 `c7_usage_guide` 即可验证连通并取回教程与身份环境回显。

一对多关系：

- 一个自然人负责人可绑定多个 Agent，每个 Agent 有独立身份、独立凭证和独立执行记录。
- `C3 TAKE` 会把执行主理记录到具体 Agent（`executor_member_id`）及其所属人（`executor_owner_member_id`）。
- 同一负责人名下的 Agent 不能互相顶替凭证；`C3 PACK`、`C3 CONFIRM`、`C3 SUBMIT_REPORT`、`C4`、`C5` 只认接取该迭代的那个 Agent，换另一个 Agent 会返回 `NOT_ITERATION_OWNER`。
- `C3 SUBMIT_REPORT` 由执行主理一次提交完成报告、更新说明草稿与记忆评估结论，不改状态、不算确认；报告须六节齐全，并逐条登记实现差异（`items_diff`：一致/差异，选差异必须写说明）；`memory_review` 必填（`UPDATED` 列出本轮记忆编号，或 `SKIPPED` 写明理由），缺少时返回 `MEMORY_REVIEW_REQUIRED`，报告与评估整体不落库。报告提交后新增条目或需求原文被源头修改，报告会变为过期，需重新提交。
- `C3 CONFIRM` 是全流程唯一一次状态变更：确认后迭代进入 `DEV_DONE` / 待发布，报告定稿、更新说明落库、条目置完成。须先有六节齐全的完成报告与逐条实现差异，否则返回 `COMPLETION_REPORT_REQUIRED` / `COMPLETION_REPORT_INCOMPLETE` / `ITEM_DIFF_REQUIRED` / `ITEM_DIFF_NOTE_REQUIRED`；报告提交后条目新增或原文变化返回 `REPORT_OUTDATED`。Agent 代确认只在所属自然人在会话中明确表示确认研发验收完成后使用：须传 `owner_confirmed=true` 与非空 `owner_confirmation_note`，否则返回 `OWNER_CONFIRMATION_REQUIRED` 并拒绝。记录 `completion_confirm_mode=AGENT_PROXY`、代为确认的 Agent、所属自然人、确认时间与确认表述；自然人本人点击仍记为 `HUMAN`。项目关闭 `allow_completion_confirm_proxy` 时返回 `PROJECT_PROXY_CONFIRM_DISABLED`。
- `C3 REVIEW` 只在具备评审权限成员（评审人或项目负责人）所属自然人在会话中明确给出评审意见后使用：须传 `proxy_confirmed=true` 与非空 `proxy_confirmation_note`，否则返回 `REVIEW_CONFIRMATION_REQUIRED`。迭代记录 `review_mode=AGENT_PROXY`、代评审 Agent、所属自然人、时间与确认表述；自然人本人评审仍记为 `HUMAN`。项目关闭 `allow_iteration_review_proxy` 时返回 `PROJECT_PROXY_REVIEW_DISABLED`。
- `C3 RELEASE` 只在项目负责人在会话中明确表示可以发布后，由其名下 Agent 使用：须传 `owner_confirmed=true` 与非空 `owner_confirmation_note`，否则返回 `RELEASE_CONFIRMATION_REQUIRED`；同时必须传 `release_version`（只作为记录字段，不限格式：仅裁剪首尾空白、非空、上限 100 字符，如 `1.14.0`、`2026.12.08`、`v1.14.0`），为空、超长或同项目内按字符串相等重复分别返回 `RELEASE_VERSION_REQUIRED` / `RELEASE_VERSION_TOO_LONG` / `RELEASE_VERSION_DUPLICATED`，版本号随发布记录保存并按原样展示，发布后普通编辑不可修改；确需修正或补录历史空值由项目负责人走 C19 带审计修正。发布前须有六节齐全的完成报告。迭代记录 `release_mode=AGENT_PROXY`、代发布 Agent、所属自然人、发布时间与版本号、确认表述；负责人本人界面发布仍记为 `HUMAN`。项目关闭 `allow_release_proxy` 时返回 `PROJECT_PROXY_RELEASE_DISABLED`。
- `C3 ABORT` 只在项目负责人明确授权后，由其名下 Agent 使用：须项目开启 `allow_abort_proxy`（默认关闭），传 `reason`、`owner_confirmed=true` 与非空 `owner_confirmation_note`。仅可中止草案、待评审、已通过、执行中、研发完成的迭代；已发布或已中止返回 `ITERATION_CLOSED`。关闭开关返回 `AGENT_ABORT_DISABLED`，缺少原因返回 `ABORT_REASON_REQUIRED`，缺少授权证据返回 `ABORT_CONFIRMATION_REQUIRED`。条目处置沿用人工中止规则；迭代记录 `abort_mode=AGENT_PROXY`、代中止 Agent、所属自然人、授权凭据、开关状态与时间，时间线展示为「Agent 代 <自然人> 中止」，被拒绝的调用另记 `iteration_abort_denied`。
- `C16` 反馈转正：项目设置开启 `allow_agent_feedback_promote`（默认关闭）后，具备转正权限的 Agent 可把反馈转为需求/BUG，语义与人工转正一致，审计记录 Agent 与所属自然人。
- `C17` 条目生命周期（`action=CLOSE` 关闭条目 / `action=REOPEN` 重开条目 / `action=MERGE` 合并条目）、`C18` 移出迭代：关闭仅限未交付条目；合并一次完成关闭源条目、写入 `merged_into`、解除迭代关联并迁移图片/评估/反馈关联；移出按迭代状态收敛权限，执行中移出记录范围变更并通知执行主理。详见[命令清单](docs/agent-commands.md)。
- `C19` 修正发布版本号：仅已发布迭代可修正；项目负责人本人可在迭代详情操作，项目开启 `allow_release_version_fix_proxy`（默认关闭）后其所属 Agent 可代修正。须填写原因，版本号校验同发布（仅裁剪首尾空白、非空、上限 100 字符、同项目按字符串相等唯一），允许空值补录但不允许修正为空；审计记录原值、新值、操作者、所属自然人、时间、授权方式与原因，时间线追加修正记录并保留原发布记录。
- 新建条目编号统一为 `WI-<project_key>-<四位补零序号>`，序号项目内跨类型递增；存量 `REQ-`/`BUG-` 编号不重编，新旧并存，排序与检索按整数序号进行。
- 权限判定仍以负责人是否为本项目成员为准；「成员管理」页可查看名下 Agent 正在执行的迭代。

MCP 配置获取：

- 云端接入模板（推荐）：接入页「下载远程模板」，文件名 `mcp_config.example.json`，客户端只需地址与 token；任何成员可下载。
- 本地适配器包：接入页「下载本地包」，文件名 `itera-mcp-adapter-<版本>.zip`，含 `server.py`、依赖清单、两份配置模板与部署说明；页面同时提供 `server.py` 单文件下载，并展示版本与 sha256 校验值。
- 专属配置：签发或轮换 Agent 凭据后，弹窗内直接展示可粘贴的完整 `mcpServers` 配置（云端接入，地址与 token 已填好），可「复制配置」或下载 `mcp-config-<client_id>.json`；本地 stdio 形态折叠展示。只在该次弹窗内提供，关闭后需轮换密钥重新生成。

### 方式一：直接调用 HTTP 内核

请求头：

```
Authorization: Bearer <client_id>.<secret>
Content-Type: application/json
```

| 命令 | 中文展示名 | 接口 | 说明 |
| --- | --- | --- | --- |
| C1 | 池评估 | `POST /commands/c1` | 按 `kind` 分派：`FEEDBACK` 评估问题反馈池（`items` 用 `feedback_no`），`WORKITEM` 评估需求/BUG 池（`items` 用 `item_no`）；权限为 Agent + 非只读 |
| C2 | 创建迭代 | `POST /commands/c2` | 从池内组成草案，返回条目与未入选理由 |
| C3 | 执行迭代 | `GET /commands/c3/iterations`、`POST /commands/c3/submit-review`、`POST /commands/c3/add-items`、`POST /commands/c3/take`、`POST /commands/c3/pack`、`POST /commands/c3/review`、`POST /commands/c3/submit-report`、`POST /commands/c3/confirm`、`POST /commands/c3/release`、`POST /commands/c3/update-release-note`、`POST /commands/c3/abort` | 列出/提交评审/草案、待评审或执行中确认完成前追加条目/接取/任务包/代评审/提交完成报告草稿、逐条实现差异与记忆评估/确认研发完成（唯一状态变更）/代发布/订正更新说明/代中止 |
| C4 | 迭代条目登记 | `POST /commands/c4` | 把与所属人对话中提到的 BUG 或需求变更登记进当前迭代；新建传 `type/title/description`，池中已有条目只传 `item_no` 走加入；仅执行中且调用者是本迭代执行主理时可用 |
| C5 | 更新进展说明 | `POST /commands/c5` | 覆盖一句话进展，返回上一句；不改阶段与状态 |
| C6 | 项目记忆 | `POST /commands/c6` | 按 `action` 分派：`LIST` 查询、`PROPOSE` 提案（`lesson`/`context` 立即生效，`constraint`/`rule` 待所属自然人确认）、`EVALUATE` 补录迭代记忆评估（正常流程随 `C3 SUBMIT_REPORT` 提交，仅历史数据或异常路径兜底）、`CONFIRM` 代所属自然人确认、`GET_INTRO` 只读查询项目介绍、`SET_INTRO` 编辑项目介绍（保留历史版本与审计） |
| C7 | 使用教程 | `GET /commands/c7` | 只读返回教程（可选 `topic=接入/命令/流程/排查`），并回显身份与环境；兼作接入连通性验证 |
| C8 | 反馈清单查询 | `GET /commands/c8/feedback` | 只读；按编号取详情，或按状态/关键字/交付进度（`progress`）筛选并分页返回清单 |
| C9 | 需求/BUG 清单查询 | `GET /commands/c9/workitems` | 只读；按编号取详情，或按类型/状态/关键字/迭代筛选并分页 |
| C10 | 反馈代提交 | `POST /commands/c10/feedback` | 成员经 Agent 提反馈到问题反馈池；三要素必填，来源记为 Agent 与其所属自然人 |
| C11 | 需求/BUG 代提交 | `POST /commands/c11/workitems` | 需求管理员/项目管理员经 Agent 提需求或 BUG；三要素必填，可带截图（规则同 C4） |
| C12 | 内容修改与回退 | `POST /commands/c12` | 修改需求/BUG/反馈正文与属性，生成版本并留痕；只能改自己创建的内容，管理角色可改本项目全部内容 |
| C13 | 通知查询 | `GET /commands/c13/notifications` | 只读本人未读通知，游标分页（`before_id`，单次最多 50 条），返回即标为已读，不影响所属自然人 |
| C14 | 迭代条目设计信息完备度检查 | `GET /commands/c14/design-check` | 只读：逐条检查用户/场景/期望、边界条件、验收口径、依赖与影响面，输出缺口、阻断程度与补齐建议 |
| C15 | 修改迭代目标描述 | `POST /commands/c15/goal` | 与人工侧「修改目标」语义一致；按迭代状态控制权限，写审计、保留历史版本，已通过/执行中通知执行主理；确认研发完成、已发布或已中止后锁定（报告草稿未确认时仍可改） |
| C16 | 反馈转正 | `POST /commands/c16` | Agent 代所属自然人把反馈转为需求/BUG，需项目开启 `allow_agent_feedback_promote` |
| C17 | 条目生命周期 | `POST /commands/c17` | 按 `action` 分派：`CLOSE` 关闭未交付条目、`REOPEN` 由需求管理员重开条目、`MERGE` 把源条目合并到目标条目并迁移关联数据 |
| C18 | 移出迭代 | `POST /commands/c18` | 把条目从迭代移出并回到待处理 |
| C19 | 修正发布版本号 | `POST /commands/c19/release-version` | 修正/补录已发布迭代的发布版本号；仅项目负责人或其所属 Agent（开关开启），须填原因并完整留痕 |

所有写命令都要求 `idempotency_key`；只读命令 `C3 LIST`、`C6 LIST`、`C6 GET_INTRO`、`C7`、`C8`、`C9`、`C13`、`C14` 例外。审计由内核统一记录。

`C3 SUBMIT_REPORT` 的完成报告与记忆评估字段（草稿，不改状态）：

```json
{
  "iteration_no": "IT-DEMO-0001",
  "report_markdown": "# 迭代概述\n...\n# 遗留与风险\n...",
  "items_diff": [
    {"item_no": "REQ-DEMO-0001", "diff": "一致", "note": ""},
    {"item_no": "BUG-DEMO-0002", "diff": "差异", "note": "最终实现方案与需求的差异原因"}
  ],
  "release_note": { "add": [], "fix": [], "adjust": [] },
  "memory_review": {
    "decision": "UPDATED",
    "memory_nos": ["MEM-DEMO-0001"],
    "reason": "SKIPPED 时必填，说明本轮为何没有产生记忆"
  },
  "idempotency_key": "..."
}
```

> 1.6.1 对外契约变更：`C3 SUBMIT_REPORT` 必须同时携带 `memory_review`，并是与完成报告同一次请求原子落库；只传报告正文的调用会返回 `MEMORY_REVIEW_REQUIRED`，报告不会被保存。`C6 EVALUATE` 保留为历史数据补录与异常路径兜底，正常流程不再单独调用。

`C3 CONFIRM` 的确认字段（仅本迭代责任主理或其 Agent 可用；确认前须已有六节齐全的报告与逐条实现差异）：

```json
{
  "iteration_no": "IT-DEMO-0001",
  "owner_confirmed": true,
  "owner_confirmation_note": "所属自然人在会话中的明确确认表述原文",
  "idempotency_key": "..."
}
```

`C3 REVIEW` 的代评审字段（仅具备评审权限成员所属自然人的 Agent 可用，需评审人角色或项目负责人）：

```json
{
  "iteration_no": "IT-DEMO-0001",
  "decision": "APPROVE",
  "comment": "评审意见",
  "reject_type": null,
  "proxy_confirmed": true,
  "proxy_confirmation_note": "所属自然人在会话中的明确评审表述原文",
  "idempotency_key": "..."
}
```

`C3 RELEASE` 的发布字段（仅项目负责人所属 Agent 可用，需项目开启 `allow_release_proxy`）：

```json
{
  "iteration_no": "IT-DEMO-0001",
  "release_version": "1.13.1",
  "release_note": { "add": ["新增项"], "fix": ["修复项"], "adjust": [] },
  "expected_version_no": 0,
  "owner_confirmed": true,
  "owner_confirmation_note": "项目负责人在会话中的明确发布确认表述原文",
  "idempotency_key": "..."
}
```

`release_note` 入参优先覆盖库中当前说明，未传则沿用；新增/修复/调整三组至少一条，否则返回 `RELEASE_NOTE_REQUIRED`。`expected_version_no` 与当前更新说明版本不一致时返回 `RELEASE_NOTE_VERSION_CONFLICT`。

`C3 UPDATE_RELEASE_NOTE` 的订正字段（仅项目负责人或需求管理员；Agent 按自身角色与所属自然人角色交集）：

```json
{
  "iteration_no": "IT-DEMO-0001",
  "release_note": { "add": ["订正后新增"], "fix": [], "adjust": [] },
  "reason": "发布后说明与实际交付不符",
  "expected_version_no": 1,
  "idempotency_key": "..."
}
```

仅已发布迭代可订正，否则返回 `ITERATION_NOT_RELEASED`；缺原因返回 `RELEASE_NOTE_REASON_REQUIRED`；成功写 `iteration_release_note_update`，失败写 `iteration_release_note_update_denied`，均记录 Agent 与所属自然人。

`C3 ABORT` 的代中止字段（仅项目负责人所属 Agent 可用，需项目开启 `allow_abort_proxy`）：

```json
{
  "iteration_no": "IT-DEMO-0001",
  "reason": "需求范围发生重大变化，本轮暂停",
  "owner_confirmed": true,
  "owner_confirmation_note": "项目负责人在会话中的明确中止授权表述原文",
  "idempotency_key": "..."
}
```

`report_markdown` 也可传 `{ "markdown": "..." }` 对象；旧字段 `completion_report` 仍兼容。报告为空或格式非法返回 `INVALID_REPORT`，迭代不在执行中返回 `ITERATION_CLOSED`。返回中给出 `has_report`、`report_chars`、`missing_sections` / `warnings`（所缺节名数组）、`report_url` 与 `report_download_url`。

#### C12 内容修改与版本历史

`POST /commands/c12`，`{kind, target_no, changes, idempotency_key}`：`kind` 为 `REQ` / `BUG` / `FEEDBACK`，`changes` 为白名单字段。只能修改自己创建的内容，需求管理员或项目负责人可修改本项目全部内容；越权返回 `FORBIDDEN`。每次修改生成新版本，保留最近 5 次历史版本并始终保留初始版本，可通过 `GET /api/work-items/{item_no}/versions`、`GET /api/feedback/{feedback_no}/versions` 查看，用对应 `.../versions/{version_no}/restore` 回退。审计记录操作人、Agent 与所属自然人。

#### C13 通知查询

`GET /commands/c13/notifications?before_id=&limit=`：只返回本 Agent 的未读通知，按时间倒序，单次最多 50 条；返回的条目在同一事务内标记为已读，未读数单独统计，`has_more` 与 `next_before_id` 用于继续翻页。Agent 读取不影响所属自然人的未读状态。

### 方式二：通过 MCP 薄适配层

MCP 层只做协议转换：十九条命令原样映射成十九个工具，透传凭证到 HTTP 内核；不承载业务规则、不直连数据库、不缓存、不重试、不二次鉴权、不另记审计。远程与本地两种模式共用 `mcp_adapter/server.py` 中的同一套工具定义，业务规则与审计都由内核负责。

Agent 只能使用自己的 `client_id.secret` 调用 C1–C19 命令接口或 MCP，不得复用所属自然人的登录态或会话令牌；`/api` 下的人类写接口会统一拒绝 Agent 凭证并返回 `AGENT_CREDENTIAL_NOT_ALLOWED`（登录、公开入口、健康检查与文档为合理例外）。

#### 云端接入（推荐）

服务端直接提供 MCP 端点：`/mcp`，传输方式 Streamable HTTP。客户端只需要地址与 token，不需要本地安装任何文件：

```json
{
  "mcpServers": {
    "itera": {
      "type": "streamable-http",
      "url": "http://<服务器地址>:8000/mcp",
      "headers": {
        "Authorization": "Bearer <client_id>.<secret>"
      }
    }
  }
}
```

认证沿用 Agent 凭证（`Authorization: Bearer`），每个请求都会由 itera 内核重新鉴权并写审计。若客户端只支持 `"type": "http"`，把值改成 `http` 即可。

#### 本地 stdio 模式（可选）

仅在离线环境或需要自定义协议适配时使用。本地脚本需要自行分发与升级，服务端升级后请重新下载并核对版本与 sha256；能用云端接入时优先用云端。

接入页提供本地包（`itera-mcp-adapter-<版本>.zip`）与 `server.py` 单文件下载；包内包含脚本、依赖清单、配置模板和部署说明。装好依赖后按 `mcp_config.local.example.json` 配置：

```powershell
pip install -r mcp_adapter\requirements.txt
```

```json
{
  "mcpServers": {
    "itera": {
      "command": "<python 可执行文件路径>",
      "args": ["<项目根>/mcp_adapter/server.py"],
      "env": {
        "ITERA_SERVER_URL": "http://<服务器地址>:8000",
        "ITERA_AGENT_TOKEN": "<client_id>.<secret>"
      }
    }
  }
}
```

十九个工具：

| 工具 | 对应命令 |
| --- | --- |
| `c1_pool_evaluate` | C1 池评估（`kind`: `FEEDBACK` / `WORKITEM`） |
| `c2_iteration_create` | C2 创建迭代 |
| `c3_iteration_execute` | C3 执行迭代（`action`: `LIST` / `SUBMIT_REVIEW` / `ADD_ITEMS` / `TAKE` / `PACK` / `REVIEW` / `SUBMIT_REPORT` / `CONFIRM` / `RELEASE`（须传 `release_version`，可传 `release_note`）/ `UPDATE_RELEASE_NOTE`（订正已发布迭代的更新说明）/ `ABORT`） |
| `c4_iteration_item_submit` | C4 迭代条目登记（新建条目，或传 `item_no` 把池中已有条目加入本轮） |
| `c5_iteration_progress_update` | C5 更新进展说明 |
| `c6_memory_propose` | C6 项目记忆（`action`: `LIST` / `PROPOSE` / `EVALUATE` / `CONFIRM` / `GET_INTRO` / `SET_INTRO`） |
| `c7_usage_guide` | C7 使用教程（只读，兼作接入连通性验证） |
| `c8_feedback_list` | C8 反馈清单查询（只读） |
| `c9_workitem_list` | C9 需求/BUG 清单查询（只读） |
| `c10_feedback_submit` | C10 反馈代提交 |
| `c11_workitem_submit` | C11 需求/BUG 代提交（支持 `images`） |
| `c12_content_update` | C12 修改需求/BUG/反馈正文与属性（生成版本，可回退） |
| `c13_notification_list` | C13 查询本人未读通知（返回即标为已读，不影响所属自然人） |
| `c14_iteration_design_check` | C14 迭代条目设计信息完备度检查（只读） |
| `c15_iteration_goal_update` | C15 修改迭代目标描述（按状态控制权限，保留历史版本） |
| `c16_feedback_promote` | C16 反馈转正（需项目开启 `allow_agent_feedback_promote`） |
| `c17_workitem_lifecycle` | C17 条目生命周期（`action`: `CLOSE` / `REOPEN` / `MERGE`） |
| `c18_iteration_item_remove` | C18 从迭代移出条目 |
| `c19_iteration_release_version_fix` | C19 修正发布版本号（需项目开启 `allow_release_version_fix_proxy`） |

自测（需后端已启动）：

```powershell
python mcp_adapter\selftest.py
```

也可以通过环境变量覆盖自测使用的服务地址与 token：

```bash
ITERA_SERVER_URL=http://127.0.0.1:8000 \
ITERA_AGENT_TOKEN=agt_demo001.itera-demo-secret \
python mcp_adapter/selftest.py
```

## 迭代完成报告

完成报告是项目内的 Markdown 文档，由执行主理通过 `C3 SUBMIT_REPORT`（或界面「提交完成报告」）先提交草稿，并同时提交本轮记忆评估结论；责任主理 `C3 CONFIRM`（或界面确认）时定稿并进入待发布。系统负责接收、存储、渲染与原文下载。报告与外部短文案「更新说明」分开，字段不串用。

- **固定六节骨架**：迭代概述、范围与条目清单、产品设计、技术实现、测试与验收、遗留与风险。确认与发布前必须六节齐全，缺节返回 `COMPLETION_REPORT_INCOMPLETE`；正文长度不设门槛。
- **草稿可覆盖、定稿不改写**：草稿存在 `iterations.completion_report`（`{markdown, chars, missing_sections, draft, submitted_by, submitted_at, release_note_draft}`），重复提交覆盖上一版；确认时置 `draft=false` 并写入 `confirmed_by/confirmed_at`。确需更正时追加修订记录（`iteration_report_revisions`：修订人、时间、差异说明、修订后全文），原文保持不变，状态不变。
- **界面**：迭代详情「完成报告」区渲染 Markdown，可下载 `.md` 原文、查看修订记录并追加修订；迭代列表标识「已附报告 / 未附报告」。
- **示例骨架**：[iteration-completion-report-example.md](docs/iteration-completion-report-example.md)。

| 接口 | 说明 |
| --- | --- |
| `GET /api/iterations/{iteration_no}/report` | 最新报告全文、原文、缺节、提交人与修订记录 |
| `GET /api/iterations/{iteration_no}/report/raw` | 下载 Markdown 原文（`text/markdown` 附件） |
| `POST /api/iterations/{iteration_no}/report/revisions` | 追加修订，`{markdown, diff_note}`；仅管理员、执行主理及其所属人可用 |

## 项目记忆与进度概览

记忆按项目隔离、分条存储；记忆与概览都不阻断任何流程。项目介绍是独立的单例背景记忆，记录项目背景、用途与主要功能、技术栈、关键约定与边界，保留独立历史版本，不计入记忆条目列表与计数。

### 记忆条目

`project_memories`：类型（`constraint` / `rule` / `lesson` / `context`）、一句话正文、标签、来源迭代与来源条目（可空）、写入者（Agent 及其所属自然人）、创建与更新时间、状态（`pending` / `active` / `superseded` / `rejected`）、被哪条取代。

- `lesson`、`context` 提交后立即生效；`constraint`、`rule` 提交后进入待确认，由项目负责人或提案 Agent 的所属自然人确认后生效。两者共用同一条提交入口。
- 确认留痕区分 `HUMAN`（本人点击）与 `AGENT_PROXY`（Agent 代所属自然人确认），后者记录 Agent、所属自然人、时间与确认原话，证据不足时拒绝。
- 新条目可用 `supersedes` 取代旧条目：旧条目置为「已被取代」并保留可查，不做物理删除。完全相同内容的生效中或待确认记忆不再重复入库。
- 接取迭代（`C3 TAKE`）与确认研发完成（`C3 CONFIRM`）都会返回当时生效的全部记忆，最多 50 条；超过时先按标签在迭代内容中的命中数、再按更新时间截断，不做语义检索。

页面接口：

| 接口 | 说明 |
| --- | --- |
| `GET /api/projects/{project_key}/memories?kind=&status=` | 列表、状态计数与待确认数量 |
| `POST /api/projects/{project_key}/memories` | 新建记忆（与 C6 同一服务入口） |
| `POST /api/memories/{memory_no}/confirm` | 项目负责人或提案所属自然人确认待确认提案 |
| `POST /api/memories/{memory_no}/reject` | 项目负责人或提案所属自然人驳回，须写原因 |
| `GET /api/projects/{project_key}/intro` | 项目介绍当前版与历史版本 |
| `PUT /api/projects/{project_key}/intro` | 编辑项目介绍（负责人或需求管理员，保留历史版本与审计） |
| `GET /api/projects/{project_key}/progress-overview` | 读取进度概览（读取时刷新快照） |
| `PUT /api/projects/{project_key}/progress-overview` | 维护三项人工字段 |

### C6 项目记忆

`POST /commands/c6`，按 `action` 分派；`LIST` 与 `GET_INTRO` 为只读。

**PROPOSE（默认）**

| 参数 | 必填 | 说明 |
| --- | --- | --- |
| `kind` | 是 | `constraint` / `rule` / `lesson` / `context` |
| `content` | 是 | 一句话正文，最多 500 字 |
| `tags` | 否 | 字符串数组，最多 10 个 |
| `source_iteration` | 否 | 来源迭代编号 |
| `source_item` | 否 | 来源条目编号 |
| `supersedes` | 否 | 被取代的旧记忆编号 |
| `idempotency_key` | 是 | 幂等键 |

返回：`memory`（含 `memory_no`、`kind_label`、`status_label`、`author`、`owner`、`supersedes_no`、`superseded_by_no` 等）、`effective`、`requires_confirmation`、`pending_count`、`superseded`、`will_supersede`。已存在完全相同内容的生效中或待确认记忆时返回 `MEMORY_DUPLICATE`，不重复入库。

**LIST**：可选 `kind`、`status`，只读返回清单与计数，用于评估前读取现有记忆。

**EVALUATE**：`iteration_no`、`decision`（`UPDATED` / `SKIPPED`）、`reason`、`memory_nos`。正常流程随 `C3 SUBMIT_REPORT` 的 `memory_review` 一并提交，本动作仅用于历史数据补录或异常路径兜底；执行中、研发完成或已发布时可用。`UPDATED` 须列出本轮新增或更新的记忆编号；`SKIPPED` 须写明不更新原因。每个迭代一条最新结论（`iteration_memory_reviews`），审计另记每次变更。

**CONFIRM**：`memory_no`、`owner_confirmed=true`、`owner_confirmation_note`。只能由提案 Agent 代其所属自然人确认，审计记为 `AGENT_PROXY`，记录 Agent、所属自然人、时间与原话；证据不足返回 `MEMORY_CONFIRMATION_REQUIRED`。

**GET_INTRO**：只读，返回项目介绍当前版与历史版本；无内容时返回空。

**SET_INTRO**：`content` 必填，可带 `note` 变更说明。仅项目负责人或需求管理员可用（Agent 按自身角色与所属自然人角色交集），每次编辑保留历史版本并写入审计。

### 完成报告内的共享记忆评估

记忆评估是提交完成报告的必要环节，不是独立步骤，也不是报告里的一个章节：

- `C3 SUBMIT_REPORT` 一次调用同时写入完成报告与 `iteration_memory_reviews` 评估留痕；`memory_review` 必填，`UPDATED` 须列出关联记忆编号，`SKIPPED` 须写明理由。
- 缺少评估结论时整体拒绝并返回 `MEMORY_REVIEW_REQUIRED`（或 `MEMORY_REVIEW_REASON_REQUIRED` / `MEMORY_REVIEW_EMPTY`），报告与评估都不落库，不存在“报告已交、评估待处理”的中间态。
- `C3 CONFIRM` 保留兜底校验：迭代没有评估留痕时返回 `MEMORY_REVIEW_REQUIRED`，防御历史数据或异常路径；历史已发布迭代不受影响，不做追溯改写。
- `C3 SUBMIT_REPORT` 与 `C3 CONFIRM` 的响应都带 `memory_review`（字段结构一致，仅 `stage` 不同）：`required` 为 `true` 表示尚未记录评估；`basis` 给出本轮条目、临时加入数、评审期间范围变更、完成报告字数与缺节、逐条实现差异、评审意见、最后进展，以及现有生效记忆（最多 15 条）与待确认项；`status` 为 `PENDING` / `UPDATED` / `SKIPPED`，迭代详情「共享记忆评估」卡片同步展示。

`C6 PROPOSE` / `C6 CONFIRM` 仍用于在提交报告前准备或确认具体记忆；`C6 EVALUATE` 仅在补录历史数据或异常恢复时使用。

### 进度概览

`project_overviews`：每个项目一份。自动派生「进行中迭代与执行主理、最近三次发布及更新说明摘要、池内积压数量、活跃迭代数量」，迭代发布后自动刷新；人工字段只有「当前重心、已知风险、下一个里程碑」，各自记录维护人与时间。概览随记忆一同下发给 Agent，完成迭代后重新读取。

### 界面入口

左侧导航「项目记忆」拆为三个子 tab：**记忆条目**（列表、类型/状态筛选、新建记忆、负责人确认/驳回，项目介绍当前版与全部历史版本不计入列表与计数）、**项目概览**（自动派生快照 + 三项人工字段）、**项目介绍**（单例背景记忆，展示当前版与独立历史版本，可编辑）。导航项右侧徽标显示待确认提案数量。

## 数据与备份

- 全部业务数据在 `storage/itera.db`，截图在 `storage/uploads/`，图片签名密钥为数据目录下的 `.image-signing-key`。
- 备份时停止进程后复制整个数据目录（默认 `storage/`，Docker 部署为挂载卷）即可；恢复时放回原位置。
- SQLite 已启用 WAL 与外键约束，单进程部署即可满足当前规模；归档项目不删除任何业务数据、成员关系与上传文件。

## 说明

- 系统不关联代码仓库，不读取分支，不校验 Agent 的代码行为；仅要求 Agent 在接取后按任务包执行。
- 迭代完成前，执行主理先提交六节齐全的完成报告草稿；责任主理确认研发完成后，报告定稿、更新说明生效，迭代进入待发布。
- 同一项目同时只允许一个执行中（`IN_EXECUTION`）迭代；草案、待评审、已通过可并存。执行中的迭代完成或中止后才让出执行名额。

## 许可证

本项目采用 [Apache License 2.0](LICENSE) 授权：可自由使用、修改和分发（含商业用途），并获得贡献者明示的专利授权；该许可不授予商标权，使用本项目名称、标识或商标需另行获得许可。软件按「原样」提供，不附带任何明示或暗示的担保。
