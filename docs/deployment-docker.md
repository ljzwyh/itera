# itera Docker 部署说明（正式版 1.3.1 / NAS 通用）

单容器镜像，内含三部分：FastAPI 后端、原生前端静态资源、远程 MCP 端点 `/mcp`。
宿主机端口 **8080**，容器内监听 8000，数据挂载到宿主机目录 `./data`。
正式版镜像标签为 `itera:1.3.1`，同源别名 `itera:latest`；飞牛 fnOS 的完整部署步骤见 [fnos-deploy.md](fnos-deploy.md)，本文只保留通用说明，两边不重复展开。

## 1. 文件清单

| 文件 | 作用 |
| --- | --- |
| `Dockerfile` | 基于 `python:3.12-slim` 安装依赖并打包后端 / 前端 / MCP 适配层 |
| `docker-compose.yml` | 端口映射、环境变量、数据卷、健康检查 |
| `.env.example` | 可配置项示例，复制为 `.env` 后生效 |
| `docker/entrypoint.sh` | 首次启动自动创建目录、按需初始化演示数据，再拉起 uvicorn |
| `.dockerignore` | 排除 `.venv`、`storage`、`data`、缓存等，缩小构建上下文 |

## 2. 首次启动

```powershell
Copy-Item .env.example .env      # 按需修改端口 / 对外地址
docker compose build
docker compose up -d
docker compose logs -f --tail 50 # Ctrl+C 退出日志
```

确认状态为 `healthy`：

```powershell
docker compose ps
# NAME         IMAGE        STATUS
# itera-test   itera:1.3.1  Up (healthy)   0.0.0.0:8080->8000/tcp
```

镜像按 `docker-compose.yml` 中的 `image: itera:1.3.1` 构建。若还需要 `latest` 别名：

```powershell
docker tag itera:1.3.1 itera:latest
```

访问地址（本机）：

| 入口 | 地址 |
| --- | --- |
| 管理端 | http://localhost:8080/ |
| 公开反馈页 | http://localhost:8080/f/DEMO |
| API 文档 | http://localhost:8080/api/docs |
| 健康检查 | http://localhost:8080/api/health |
| 远程 MCP | http://localhost:8080/mcp |

## 3. 演示数据与账号

`ITERA_SEED_DEMO=1`（默认）时，容器启动检测到数据库不存在会自动执行 `seed_demo.py`，日志会打印账号与 Agent 凭据。

| 账号 | 密码 | 角色 |
| --- | --- | --- |
| `admin` | `itera123` | 项目管理员（张明） |
| `qa` | `itera123` | 需求管理员（陈可） |
| `dev` | `itera123` | 执行人（王涛） |
| `reviewer` | `itera123` | 评审人（李静） |

演示项目 `DEMO` 含 8 条反馈、9 条需求/BUG 条目、项目记忆与进度概览。

Agent 凭据（MCP 与命令接口共用）：

```
client_id: agt_demo001
token:     agt_demo001.itera-demo-secret
```

凭据同时写入 `/data/demo-agent-token.txt`，对应宿主机 `data/demo-agent-token.txt`。

常用操作：

```powershell
# 手工补初始化（脚本幂等：DEMO 项目已存在则跳过）
docker compose exec itera-test python seed_demo.py

# 关闭自动初始化，从空库开始（测试正式流程时）
# .env 中设置 ITERA_SEED_DEMO=0，然后：
docker compose down
Remove-Item -Recurse -Force .\data      # 会清空全部数据，先备份
docker compose up -d
```

系统没有公开注册入口。需要新管理员时，用管理员账号登录后在项目成员设置中创建，或参考 `seed_demo.py` 的 `_account` / `_member` 写法在容器内执行脚本。

## 4. 环境变量

在 `.env` 中覆盖（compose 会自动读取），示例值即默认值。

| 变量 | 示例 | 说明 |
| --- | --- | --- |
| `ITERA_HTTP_PORT` | `8080` | 宿主机映射端口，不占用本机既有的 8000 |
| `ITERA_PUBLIC_URL` | `http://localhost:8080` | 对外访问基址，用于图片签名链接；反代后必须改成外部地址 |
| `ITERA_SESSION_TTL_HOURS` | `12` | 登录会话有效期（小时） |
| `ITERA_MAX_IMAGES` | `6` | 单条反馈 / 条目 / 完成报告最多图片数 |
| `ITERA_IMAGE_THUMB_EDGE` | `1600` | 缩略图最长边（px），实测低于 1600 小字会发虚，不建议下调 |
| `ITERA_IMAGE_SIGNING_KEY_PATH` | `/data/.image-signing-key` | 签名密钥文件，随卷持久化 |
| `ITERA_DATA_DIR` | `/data` | 容器内数据目录（compose 已固定） |
| `ITERA_DB_PATH` | `/data/itera.db` | SQLite 文件 |
| `ITERA_UPLOAD_DIR` | `/data/uploads` | 图片原图与缩略图 |
| `ITERA_HOST` | `0.0.0.0` | 必须为 `0.0.0.0`，否则宿主访问不到 |
| `ITERA_PORT` | `8000` | 容器内监听端口，配合端口映射使用 |
| `ITERA_INTERNAL_URL` | `http://127.0.0.1:8000` | MCP 转发到自身内核实用的地址 |
| `ITERA_SEED_DEMO` | `1` | 数据库不存在时是否自动写入演示数据 |

## 5. 数据持久化与宿主机路径

默认使用**绑定挂载**，容器删除重建不影响数据：

| 容器内 | 宿主机（本机） | 内容 |
| --- | --- | --- |
| `/data` | `./data`（项目目录下） | `itera.db`（含 `-wal` / `-shm`）、`uploads/` 原图与缩略图、`.image-signing-key`、`demo-agent-token.txt` |

换成**命名卷**（如 NAS 的图形界面更省心）：注释 `docker-compose.yml` 中 `- ./data:/data`，启用 `- itera-data:/data` 与底部 `volumes:` 段。命名卷在 Linux 宿主机上的实际路径为：

```
/var/lib/docker/volumes/itera_itera-data/_data
```

查看确认：`docker volume inspect itera_itera-data`

## 6. 备份与恢复

SQLite 使用 WAL 模式，直接复制运行中的目录可能拿到不一致快照。推荐先停容器再拷贝：

```powershell
docker compose stop
Copy-Item -Recurse -Force .\data "D:\backup\itera-$(Get-Date -Format yyyyMMdd-HHmm)"
docker compose start
```

或不中断服务，用 SQLite 在线备份：

```powershell
docker compose exec itera-test python -c "import sqlite3;s=sqlite3.connect('/data/itera.db');d=sqlite3.connect('/data/itera-backup.db');s.backup(d);d.close()"
Copy-Item .\data\itera-backup.db "D:\backup\itera-$(Get-Date -Format yyyyMMdd-HHmm).db"
```

图片在 `data/uploads/`，备份时需要与数据库一起拷贝（签名密钥 `.image-signing-key` 也建议保留，否则已有签名链接会失效）。

恢复：停容器 → 用备份覆盖 `data/` → 启动。

## 7. 升级镜像

### 从 1.3.0 升到 1.3.1

```powershell
# 1. 保留旧镜像，便于回滚
docker tag itera:1.3.0 itera:backup-20261124

# 2. 导入新归档（或在本机执行 docker compose build）
docker load -i dist\itera-1.3.1_2026-11-24.tar
docker tag itera:1.3.1 itera:latest

# 3. 重建容器（数据卷 ./data 原样保留）
docker compose up -d --force-recreate
docker compose logs --tail 30
docker compose ps
```

- 1.3.1 调整：取消「指定评审人」，任何具备评审权限的成员（评审人或项目负责人）都可评审；`iterations` 新增 `reviewed_by_member_id`，记录实际评审人（Agent 代评审记所属自然人），旧 `reviewer_member_id` 仅作历史兼容。提交评审改为创建者或项目管理角色可操作，不再要求指定评审人。
- 1.3.1 新增：`C4 SUBMIT_REVIEW`（提交评审）与 `C4 ADD_ITEMS`（草案与待评审阶段追加池内条目）两个动作，MCP 工具 `c4_iteration_execute` 同步支持。
- 1.3.0 新增：成员移出与账号删除（`members` 增加 `removed_at` / `deleted_at`）、执行主理缺失处置（`iterations` 增加 `executor_missing_at` / `executor_missing_reason`）、系统与项目日志操作人快照（`system_audit_logs.actor_name`，`audit_logs.actor_account_id` / `actor_name`）。
- 启动迁移只做 `ALTER TABLE ADD COLUMN` 与索引补齐，不删列、不改列类型；项目日志会尝试按历史 payload 与系统日志回填操作人，可回填的写入名称，回填不了的展示为「系统管理员（账号不可考）」。迁移可重复执行，历史数据不受影响。
- 升级后建议打开管理端确认版本为 `1.3.1`，调用一次 `c8_usage_guide` 确认教程版本为 `1.11.0`、工具数为 13。
- 回滚：把 `docker-compose.yml` 的 `image` 改回 `itera:1.3.0` 后重建容器；新增列对旧版本无影响。

### 从 1.0.0 升到 1.1.0

```powershell
# 1. 保留旧镜像，便于回滚
docker tag itera:1.0.0 itera:backup-20261123

# 2. 导入新归档（或在本机执行 docker compose build）
docker load -i dist\itera-1.1.0_2026-11-23.tar
docker tag itera:1.1.0 itera:latest

# 3. 重建容器（数据卷 ./data 原样保留，不迁移）
docker compose up -d --force-recreate
docker compose logs --tail 30
docker compose ps
```

- 1.1.0 未改表结构，直接覆盖容器即可；`data/` 里的数据库、上传文件与凭据文件都不动。
- 升级后建议打开管理端确认版本为 `1.1.0`，再调用一次 `c8_usage_guide` 验证 Agent 通路。
- 离线升级（NAS 导入新归档）见 [fnos-deploy.md](fnos-deploy.md) 的「升级与回滚」。
- 回滚：把 `docker-compose.yml` 的 `image` 改回 `itera:1.0.0`，执行 `docker compose up -d --force-recreate`；数据保持当前状态。
- 升级前建议先做一次第 6 节的备份。

## 8. NAS 部署差异

**卷路径**：NAS 上用绝对路径替换相对路径，例如群晖 `/volume1/docker/itera/data`、威联通 `/share/Container/itera/data`、飞牛 fnOS `/vol1/docker/itera/data`（以存储管理里显示的挂载路径为准，也可能是 `/vol2`）。目录不要放在会休眠、会被同步客户端改写的共享目录。容器内以 root 运行，普通共享目录通常可直接写入；若遇到 `unable to open database file`，检查目录是否只读或被 ACL 限制。

**端口映射**：NAS 上 8080 常被占，改 `.env` 中 `ITERA_HTTP_PORT`（如 `18080`），容器内仍是 8000。群晖 Container Manager / 威联通 Container Station / 飞牛 Docker 应用用「项目 / 应用程序」导入本目录的 `docker-compose.yml` 即可；飞牛的具体界面步骤与图形导入镜像方式见 [fnos-deploy.md](fnos-deploy.md)。

**反向代理**：建议只暴露 443，由反代转发到 NAS 的 8080。关键配置：

```nginx
location / {
    proxy_pass http://127.0.0.1:8080;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-Proto $scheme;
    client_max_body_size 12m;      # 单张图片上限 10MB，留余量
}
location /mcp {
    proxy_pass http://127.0.0.1:8080;
    proxy_http_version 1.1;
    proxy_set_header Connection "";
    proxy_buffering off;           # Streamable HTTP 需要流式返回
    proxy_read_timeout 3600s;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-Proto $scheme;
}
```

- 反代生效后**必须**把 `ITERA_PUBLIC_URL` 改为外部地址（如 `https://itera.example.com`），否则签名图片链接会指向内网地址导致 403 或打不开。
- `/mcp` 不要开启响应缓冲、不要设置过短的读超时，否则 MCP 初始化握手会断。
- 使用 HTTPS 时，MCP 客户端地址填 `https://itera.example.com/mcp`。

**MCP 客户端配置**（云端接入，推荐）：

```json
{
  "mcpServers": {
    "itera": {
      "url": "http://192.168.1.10:8080/mcp",
      "headers": { "Authorization": "Bearer agt_demo001.itera-demo-secret" }
    }
  }
}
```

## 9. 启动自检清单（本机实测）

```powershell
Invoke-RestMethod http://localhost:8080/api/health
```

| 检查项 | 方法 | 实测结果 |
| --- | --- | --- |
| 健康检查 | `GET /api/health` | `ok=true`，容器状态 `Up (healthy)` |
| 登录 | `POST /api/auth/login`，admin / itera123 | `ok=true`，返回 DEMO 项目成员身份 |
| 公开反馈页 | `GET /f/DEMO` | HTTP 200，返回公开反馈页 HTML |
| 公开项目接口 | `GET /api/public/projects/DEMO` | `ok=true`，项目名「演示项目 · 客户服务平台」 |
| MCP 未授权 | `POST /mcp` 无 Bearer | HTTP 401 |
| MCP 初始化 | `POST /mcp` + Bearer，`initialize` | HTTP 200，返回协议能力与工具说明 |
| MCP 工具列表 | `tools/list` | c1–c14 十四个工具齐全 |
| 数据持久化 | `docker compose down` 后 `up -d` | 数据库哈希不变，原账号仍可登录 |

## 10. 故障排查

- **构建卡在拉取 `python:3.12-slim`**：Docker Hub 不可达时，先在可联网环境 `docker pull python:3.12-slim` 导入，或在 Docker Desktop / NAS 配置国内镜像加速；本机已有该镜像时可直接 `docker compose build`。
- **启动即退出**：看 `docker compose logs`，多为 `/data` 无写权限或端口被占用。
- **页面能开但登录 401 / 图片 403**：检查 `ITERA_PUBLIC_URL` 是否与实际访问地址一致。
- **MCP 一直 `health: starting` 后转 unhealthy**：健康检查走容器内 `127.0.0.1:8000`，确认未改动 `ITERA_PORT`。
