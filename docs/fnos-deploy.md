# 飞牛 fnOS 部署说明（itera 1.3.0）

本文只写飞牛 fnOS 特有的部分：镜像导入、数据目录、Compose / `docker run` 示例、反代与首次启动注意事项。
通用环境变量、健康检查、数据表结构与排查项见 [deployment-docker.md](deployment-docker.md)，两文不重复。

## 1. 前置确认

- 镜像为 `linux/amd64`，适用 x86_64 的飞牛设备；ARM 机型不能直接运行（见第 7 节）。
- 正式版标签：`itera:1.3.0`，同源别名 `itera:latest`。
- 归档文件：`itera-1.3.0_2026-11-24.tar`（1.0.0 / 1.1.0 / 1.2.0 的旧包保留，不覆盖）。
- 需要 fnOS 已安装「Docker」应用；终端操作用 SSH 登录后 `sudo -i`。

## 2. 数据目录放哪

fnOS 的存储空间通常挂载为 `/vol1`、`/vol2`，Docker 数据建议放在存储空间下的独立目录：

```bash
mkdir -p /vol1/docker/itera/data
```

- 实际卷名以「存储管理」里显示的挂载路径为准；不确定时用 `df -h` 或 `ls /vol1` 确认。
- 不要放在系统盘、休眠盘或会被同步客户端改写的共享目录，避免 SQLite 写入异常。
- 容器内统一挂到 `/data`，其中会生成 `itera.db`、`uploads/`、`.image-signing-key`、`demo-agent-token.txt`。

## 3. 导入镜像（两种方式）

### 方式 A：Docker 应用图形界面

1. 打开 fnOS「Docker」应用 → 「镜像」。
2. 选择「导入」/「添加镜像」，选中 `itera-1.3.0_2026-11-24.tar`，等待导入完成。
3. 镜像列表出现 `itera`，标签 `1.3.0`；如需 `latest`，在终端执行 `docker tag itera:1.3.0 itera:latest`。

### 方式 B：SSH 终端

```bash
docker load -i /vol1/docker/itera-1.3.0_2026-11-24.tar
docker images | grep itera
# itera   1.3.0   ...   约 306MB
```

导入后可删掉 tar 包，或留作回滚备份。

## 4. 启动容器

### 4.1 docker compose（推荐）

在 `/vol1/docker/itera/docker-compose.yml` 写入：

```yaml
name: itera

services:
  itera:
    image: itera:1.3.0
    container_name: itera
    restart: unless-stopped
    ports:
      - "8080:8000"
    environment:
      ITERA_DATA_DIR: /data
      ITERA_DB_PATH: /data/itera.db
      ITERA_UPLOAD_DIR: /data/uploads
      ITERA_IMAGE_SIGNING_KEY_PATH: /data/.image-signing-key
      ITERA_HOST: 0.0.0.0
      ITERA_PORT: "8000"
      ITERA_INTERNAL_URL: http://127.0.0.1:8000
      # 改成 NAS 的实际访问地址；反代后改成 https 域名
      ITERA_PUBLIC_URL: http://192.168.1.10:8080
      ITERA_SESSION_TTL_HOURS: "12"
      ITERA_MAX_IMAGES: "6"
      ITERA_IMAGE_THUMB_EDGE: "1600"
      # 首次启动（数据库不存在）时写入演示数据；库已存在时该值无效
      ITERA_SEED_DEMO: "1"
    volumes:
      - /vol1/docker/itera/data:/data
```

启动与查看：

```bash
cd /vol1/docker/itera
docker compose up -d
docker compose ps          # 约 20 秒后变为 Up (healthy)
docker compose logs -f --tail 50
```

也可以不用终端：Docker 应用 →「Compose / 项目」→ 新建项目，选择该目录或粘贴上面的内容。

### 4.2 docker run

```bash
docker run -d --name itera --restart unless-stopped \
  -p 8080:8000 \
  -v /vol1/docker/itera/data:/data \
  -e ITERA_PUBLIC_URL=http://192.168.1.10:8080 \
  -e ITERA_SEED_DEMO=1 \
  itera:1.3.0
```

`docker run` 方式下其余变量使用镜像内默认值；需要覆盖时继续追加 `-e`。完整变量表见 [deployment-docker.md](deployment-docker.md) 第 4 节。

### 4.3 验证

```bash
curl http://127.0.0.1:8080/api/health
# {"ok":true,"data":{"status":"ok",...}}
docker ps --filter name=itera --format "{{.Status}}"
```

浏览器打开 `http://<NAS-IP>:8080/`，公开反馈页为 `/f/DEMO`。

## 5. ITERA_PUBLIC_URL、外网与反向代理

`ITERA_PUBLIC_URL` 决定两件事：MCP 配置文本里的服务地址、图片签名链接的基址。填错的典型症状是「页面能开、登录正常，但图片 403、Agent 连不上」。

- 只在内网用：填 `http://192.168.1.10:8080`（NAS 局域网 IP + 实际映射端口）。
- 通过域名 / 外网访问：必须改成最终外部地址，如 `https://itera.example.com`，并与反代一致。
- 改了端口、域名或协议（http→https）后，改环境变量并重建容器才生效。

反代要点（Nginx 完整片段见 [deployment-docker.md](deployment-docker.md) 第 8 节）：

- 只暴露 443，转发到 NAS 的 8080；`client_max_body_size 12m`（单图 10MB 留余量）。
- `/mcp` 必须关闭响应缓冲（`proxy_buffering off`）并使用长读超时，否则 MCP 握手会断。
- 传递 `Host` 与 `X-Forwarded-Proto`；HTTPS 下 `ITERA_PUBLIC_URL` 用 `https://`。
- 不要对 `/api`、`/mcp` 做缓存或改写路径。
- fnOS 自带反向代理（若当前版本提供）可用；也可以用 Lucky、Nginx Proxy Manager 等容器承担。

## 6. 首次启动与演示账号风险

数据库不存在且 `ITERA_SEED_DEMO=1` 时，容器自动执行 `seed_demo.py`，创建演示项目 `DEMO`、四个演示账号（`admin` / `qa` / `dev` / `reviewer`，密码均为 `itera123`）和演示 Agent（`agt_demo001.itera-demo-secret`）。这些凭据同样是公开文档内容：

- 初始化阶段只在内网进行，不要把 8080 直接映射到公网，也不要在路由器上做端口转发。
- 系统没有在线改密接口；需要消除默认账号风险时，二选一：
  1. 在空库状态下用自定义初始化（参考 `seed_demo.py` 的 `_account` / `_member` 写法，替换用户名与密码）后再启动；
  2. 保持内网隔离，登录后立即创建正式成员与项目，演示项目仅作验收用途。
- 演示 Agent 凭据会在接入教程里公开出现，正式使用时为每个成员单独签发 Agent，停用或轮换演示凭据。
- 首次启动约 20 秒健康检查转 healthy；日志里会打印初始化结果，确认无异常再继续。

## 7. 架构不匹配（ARM 机型）

`itera:1.3.0` 是 `linux/amd64` 镜像，ARM 架构的飞牛设备加载后启动会报 `exec format error`。此时需改用多架构构建：

```bash
docker buildx build --platform linux/arm64 --output type=docker -t itera:1.3.0 .
```

在有 buildx 的 x86 环境构建（需 QEMU 模拟）或直接在 ARM 设备上构建，再 `docker save` 导出对应架构的归档。基础镜像 `python:3.12-slim` 有 arm64 版本，源码无需改动。

## 8. 备份、升级与回滚

**备份**（建议升级前做）：

```bash
cd /vol1/docker/itera
docker compose stop
tar -czf /vol1/docker/itera-backup-$(date +%Y%m%d-%H%M).tar.gz data
docker compose start
```

必须整个 `data/` 一起备份，尤其 `.image-signing-key` 与 `uploads/`；只备份 `itera.db` 会导致历史图片签名链接失效。在线备份与恢复细节见 [deployment-docker.md](deployment-docker.md) 第 6 节。

**从 1.2.0 升级到 1.3.0**：

```bash
docker tag itera:1.2.0 itera:backup-$(date +%Y%m%d)   # 留回滚点
docker load -i /vol1/docker/itera-1.3.0_2026-11-24.tar
docker tag itera:1.3.0 itera:latest
docker compose up -d --force-recreate
docker compose ps
```

- `data/` 数据卷原样保留；1.3.0 新增成员移出与账号删除（`members.removed_at` / `deleted_at`）、执行主理缺失处置（`iterations.executor_missing_at` / `executor_missing_reason`）、日志操作人快照（`system_audit_logs.actor_name`、`audit_logs.actor_account_id` / `actor_name`），启动时自动迁移。
- 迁移只加列与补索引，不删列、不改列类型；项目日志会尽量回填历史操作人，回填不了的显示「系统管理员（账号不可考）」。
- 新归档的标签是 `1.3.0`，`docker-compose.yml` 的 `image` 要同步改成 `itera:1.3.0`。
- 回滚到 1.2.0 时，新增列不会影响旧版本读取；若需保留历史日志操作人口径，回滚前先导出日志。

**从 1.0.0 升级到 1.1.0**：

```bash
docker tag itera:1.0.0 itera:backup-$(date +%Y%m%d)   # 留回滚点
docker load -i /vol1/docker/itera-1.1.0_2026-11-23.tar
docker tag itera:1.1.0 itera:latest
docker compose up -d --force-recreate
docker compose ps
```

- `data/` 数据卷原样保留，不迁移；1.1.0 未改表结构。
- 新归档的标签是 `1.1.0`，`docker-compose.yml` 的 `image` 要同步改成 `itera:1.1.0`。

**回滚**：

```bash
# 把 docker-compose.yml 的 image 改回 itera:1.0.0 后执行
docker compose up -d --force-recreate
```

若新版本改过数据库结构，回滚镜像的同时要用升级前的 `data/` 备份覆盖，单回滚镜像不够。
