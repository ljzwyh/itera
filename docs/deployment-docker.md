# itera Docker 部署说明（正式版 1.16.0 / NAS 通用，2026-12-12）

单容器镜像，内含三部分：FastAPI 后端、原生前端静态资源、远程 MCP 端点 `/mcp`。
宿主机端口 **8080**，容器内监听 8000，数据挂载到宿主机目录 `./data`。
镜像来自 Docker Hub：`ljz89922771/itera:1.16.0`（1.4.0 是首个公开发布版本）；飞牛 fnOS 的完整部署步骤见 [fnos-deploy.md](fnos-deploy.md)，本文只保留通用说明，两边不重复展开。

> **1.16.0 已正式发布**：`ljz89922771/itera:1.16.0` 与 `latest` 指向同一镜像（`linux/amd64`）。该版本在 1.15.0 基础上新增带工具栏的 Markdown 编辑器（粘贴截图自动上传）、通用文件附件（图片/PDF/Office/日志/zip/录屏，单条 6 个、文件 ≤50MB）、反馈与条目详情附件区合并，以及项目级「允许公开反馈页上传附件」开关（默认关闭）；C20 附件上传支持任意允许类型。MCP 工具数为 20，属兼容升级，无需改客户端配置。此前用于部署验证的 `1.16.0-beta` 保留在仓库中仅作对照，不再更新。

## 1. 文件清单

| 文件 | 作用 |
| --- | --- |
| `Dockerfile` | 基于 `python:3.12-slim` 安装依赖并打包后端 / 前端 / MCP 适配层 |
| `docker-compose.yml` | 端口映射、环境变量、数据卷、健康检查 |
| `.env.example` | 可配置项示例，复制为 `.env` 后生效 |
| `docker/entrypoint.sh` | 首次启动自动创建目录、按需初始化演示数据，再拉起 uvicorn |
| `.dockerignore` | 排除 `.venv`、`storage`、`data`、缓存等，缩小构建上下文 |

## 2. 首次启动

从 Docker Hub 拉取并启动：

```bash
docker pull ljz89922771/itera:1.16.0
docker compose up -d
docker compose logs -f --tail 50   # Ctrl+C 退出日志
```

也可以直接运行容器：

```bash
docker run -d --name itera \
  -p 8080:8000 \
  -v itera-data:/data \
  -e ITERA_PUBLIC_URL=http://<服务器地址>:8080 \
  -e ITERA_SEED_DEMO=1 \
  ljz89922771/itera:1.16.0
```

确认状态为 `healthy`：

```bash
docker compose ps
# NAME   IMAGE                         STATUS
# itera  ljz89922771/itera:1.16.0     Up (healthy)   0.0.0.0:8080->8000/tcp
```

镜像默认标签为 `ljz89922771/itera:1.16.0`；需要自行构建时在仓库根目录执行 `docker compose build`。

访问地址（把 `<服务器地址>` 换成实际地址）：

| 入口 | 地址 |
| --- | --- |
| 管理端 | `http://<服务器地址>:8080/` |
| 公开反馈页 | `http://<服务器地址>:8080/f/DEMO` |
| API 文档 | `http://<服务器地址>:8080/api/docs` |
| 健康检查 | `http://<服务器地址>:8080/api/health` |
| 远程 MCP | `http://<服务器地址>:8080/mcp` |

## 3. 初始账号与超管密码

首次启动时，如果数据库里还没有超管，系统会自动创建：

| 项 | 默认值 |
| --- | --- |
| 登录账号 | `admin` |
| 密码 | `admin123` |
| 显示名 | `超管` |

- 初始化只执行一次；之后在「系统管理 → 账号」中修改的密码以数据库为准，重启容器、重新部署都不会被覆盖。
- 超管本人可在「系统管理 → 账号」中对自己的账号点「修改密码」；其他管理员看不到可操作入口。
- 忘记密码：SSH 登录部署机后执行（容器名按实际部署调整，默认 `itera`）：

```bash
docker exec itera python /app/reset_admin_password.py
```

- 重置命令只把超管密码改回 `admin123` 并让该账号现有会话失效，不改账号、项目与业务数据。
- 首次登录后请立即修改默认密码。

### 演示数据（ITERA_SEED_DEMO=1）

`ITERA_SEED_DEMO=1`（默认）时，容器启动检测到数据库不存在会自动执行 `seed_demo.py`，日志会打印账号与 Agent 凭据。演示账号 `admin` 会在首次启动后成为超管，密码为 `admin123`；其余演示账号密码为 `itera123`。

| 账号 | 密码 | 角色 |
| --- | --- | --- |
| `admin` | `admin123` | 超管 + 项目管理员（张明） |
| `qa` | `itera123` | 需求管理员（陈可） |
| `dev` | `itera123` | 执行人（王涛） |
| `reviewer` | `itera123` | 评审人（李静） |

演示项目 `DEMO` 含 8 条反馈、9 条需求/BUG 条目、项目记忆与进度概览。

Agent 凭据（MCP 与命令接口共用）：

```
client_id: agt_demo001
token:     agt_demo001.itera-demo-secret
```

凭据同时写入数据目录下的 `demo-agent-token.txt`。

常用操作：

```bash
# 手工补初始化（脚本幂等：DEMO 项目已存在则跳过）
docker compose exec itera python seed_demo.py

# 关闭自动初始化，从空库开始（测试正式流程时）
# .env 中设置 ITERA_SEED_DEMO=0，然后清空数据目录后重新启动
```

系统没有公开注册入口。需要新管理员时，由系统管理员在「系统管理 → 账号」中创建账号，并在「项目管理」中指派负责人或派遣成员。

## 4. 环境变量

在 `.env` 中覆盖（compose 会自动读取），示例值即默认值。

| 变量 | 示例 | 说明 |
| --- | --- | --- |
| `ITERA_HTTP_PORT` | `8080` | 宿主机映射端口 |
| `ITERA_PUBLIC_URL` | `http://<服务器地址>:8080` | 对外访问基址，用于图片签名链接；反代后必须改成外部地址 |
| `ITERA_SESSION_TTL_HOURS` | `12` | 登录会话有效期（小时） |
| `ITERA_MAX_IMAGES` | `6` | 单条反馈 / 条目 / 完成报告最多附件数（图片与文件合计） |
| `ITERA_MAX_FILE_BYTES` | `52428800` | 非图片附件单文件大小上限（字节，默认 50MB） |
| `ITERA_IMAGE_DRAFT_TTL_HOURS` | `24` | C20 与网页暂存附件保留时长（小时），超过且未挂载会被清理；`0` 表示不按时间清理 |
| `ITERA_IMAGE_DRAFT_CLEANUP` | `1` | 是否启用暂存附件自动清理；`0` 关闭（关闭后 draft 附件会一直保留） |
| `ITERA_IMAGE_THUMB_EDGE` | `1600` | 缩略图最长边（px），低于该值时小字可能发虚，不建议下调 |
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

| 容器内 | 宿主机 | 内容 |
| --- | --- | --- |
| `/data` | `./data`（项目目录下） | `itera.db`（含 `-wal` / `-shm`）、`uploads/` 原图与缩略图、`.image-signing-key`、`demo-agent-token.txt` |

换成**命名卷**（如 NAS 的图形界面更省心）：注释 `docker-compose.yml` 中 `- ./data:/data`，启用 `- itera-data:/data` 与底部 `volumes:` 段。命名卷在 Linux 宿主机上的实际路径为：

```
/var/lib/docker/volumes/itera_itera-data/_data
```

查看确认：`docker volume inspect itera_itera-data`

## 6. 备份与恢复

SQLite 使用 WAL 模式，直接复制运行中的目录可能拿到不一致快照。推荐先停容器再拷贝：

```bash
docker compose stop
tar -czf itera-backup-$(date +%Y%m%d-%H%M).tar.gz data
docker compose start
```

或不中断服务，用 SQLite 在线备份：

```bash
docker compose exec itera python -c "import sqlite3;s=sqlite3.connect('/data/itera.db');d=sqlite3.connect('/data/itera-backup.db');s.backup(d);d.close()"
cp data/itera-backup.db itera-backup-$(date +%Y%m%d-%H%M).db
```

图片在 `data/uploads/`，备份时需要与数据库一起拷贝（签名密钥 `.image-signing-key` 也建议保留，否则已有签名链接会失效）。

恢复：停容器 → 用备份覆盖 `data/` → 启动。

## 7. 升级镜像

1.16.0 为当前版本，1.4.0 是项目的首个公开发布版本。后续升级按新版本标签拉取即可，数据卷保持不动：

```bash
# 1. 升级前先做一次第 6 节的备份
# 2. 修改 docker-compose.yml 中的镜像标签为新版本，或直接指定
docker pull ljz89922771/itera:<新版本>

# 3. 重建容器（数据卷原样保留）
docker compose up -d --force-recreate
docker compose logs --tail 30
docker compose ps
```

- 启动迁移只做 `ALTER TABLE ADD COLUMN`、建缺失表与索引补齐，不删列、不改列类型；迁移可重复执行，历史数据不受影响。
- **1.15.0 为破坏性变更**：MCP 适配层为 2.0.0、工具数收敛为 19（C1 合并原反馈池与需求池评估，C17 合并原关闭与合并条目），旧 MCP 工具名全部失效；升级后必须重连 MCP 客户端并重新拉取 `tools/list`。
- **1.16.0 为兼容升级**：MCP 工具数为 20（新增 `c20_image_upload` 附件上传），Agent 文档版本 2.1.0，旧工具名与旧参数仍可用；重连并重新拉取 `tools/list` 即可看到新工具。
- 升级后打开管理端确认版本号，调用一次 `c7_usage_guide` 确认教程版本与工具数（当前版本为 20 个工具）。
- 回滚：把 `docker-compose.yml` 的 `image` 改回上一个版本标签后重建容器；新增列与新表对旧版本无影响。若新版本改过数据结构，回滚时需同时用升级前的数据目录备份恢复。

## 8. NAS 部署差异

**卷路径**：NAS 上用绝对路径替换相对路径，例如群晖 `/volume1/docker/itera/data`、威联通 `/share/Container/itera/data`、飞牛 fnOS `/vol1/docker/itera/data`（以存储管理里显示的挂载路径为准，也可能是 `/vol2`）。目录不要放在会休眠、会被同步客户端改写的共享目录。容器内以 root 运行，普通共享目录通常可直接写入；若遇到 `unable to open database file`，检查目录是否只读或被 ACL 限制。

**端口映射**：NAS 上 8080 常被占，改 `.env` 中 `ITERA_HTTP_PORT`（如 `18080`），容器内仍是 8000。群晖 Container Manager / 威联通 Container Station / 飞牛 Docker 应用用「项目 / 应用程序」导入本目录的 `docker-compose.yml` 即可；飞牛的具体界面步骤与图形导入镜像方式见 [fnos-deploy.md](fnos-deploy.md)。

**反向代理**：建议只暴露 443，由反代转发到 NAS 的 8080。关键配置：

```nginx
location / {
    proxy_pass http://127.0.0.1:8080;
    proxy_set_header Host $host;
    proxy_set_header X-Forwarded-Proto $scheme;
    client_max_body_size 68m;      # 单文件上限 50MB（base64 约 66.7MB），留余量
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

## 9. 启动自检清单

```bash
curl http://localhost:8080/api/health
```

| 检查项 | 方法 | 预期结果 |
| --- | --- | --- |
| 健康检查 | `GET /api/health` | `ok=true`，容器状态 `Up (healthy)` |
| 登录 | `POST /api/auth/login`，admin / admin123 | `ok=true`，返回超管身份 |
| 公开反馈页 | `GET /f/DEMO` | HTTP 200，返回公开反馈页 HTML |
| 公开项目接口 | `GET /api/public/projects/DEMO` | `ok=true`，项目名「演示项目 · 客户服务平台」 |
| MCP 未授权 | `POST /mcp` 无 Bearer | HTTP 401 |
| MCP 初始化 | `POST /mcp` + Bearer，`initialize` | HTTP 200，返回协议能力与工具说明 |
| MCP 工具列表 | `tools/list` | c1–c19 十九个工具齐全 |
| 数据持久化 | `docker compose down` 后 `up -d` | 数据库哈希不变，原账号仍可登录 |

## 10. 故障排查

- **构建卡在拉取 `python:3.12-slim`**：Docker Hub 不可达时，先在可联网环境 `docker pull python:3.12-slim` 导入，或在 Docker Desktop / NAS 配置国内镜像加速；若已缓存该基础镜像，可直接 `docker compose build`。
- **启动即退出**：看 `docker compose logs`，多为 `/data` 无写权限或端口被占用。
- **页面能开但登录 401 / 图片 403**：检查 `ITERA_PUBLIC_URL` 是否与实际访问地址一致。
- **MCP 一直 `health: starting` 后转 unhealthy**：健康检查走容器内 `127.0.0.1:8000`，确认未改动 `ITERA_PORT`。
