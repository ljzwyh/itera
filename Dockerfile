# itera 单容器镜像：FastAPI 内核 + 前端静态资源 + 远程 MCP 端点（/mcp）
FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# 先装依赖，代码变更时可复用这一层缓存
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

# 后端、前端、MCP 适配层、初始化脚本与接口文档
COPY backend ./backend
COPY frontend ./frontend
COPY mcp_adapter ./mcp_adapter
COPY docs ./docs
COPY run.py seed_demo.py reset_admin_password.py ./
COPY LICENSE ./
COPY docker/entrypoint.sh /usr/local/bin/itera-entrypoint
RUN chmod +x /usr/local/bin/itera-entrypoint && sed -i 's/\r$//' /usr/local/bin/itera-entrypoint

# 运行时可被 compose / docker run 覆盖
ENV ITERA_DATA_DIR=/data \
    ITERA_HOST=0.0.0.0 \
    ITERA_PORT=8000 \
    ITERA_SEED_DEMO=1

EXPOSE 8000
VOLUME ["/data"]

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
    CMD python -c "import urllib.request;urllib.request.urlopen('http://127.0.0.1:8000/api/health', timeout=3)"

ENTRYPOINT ["itera-entrypoint"]
