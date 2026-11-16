#!/bin/sh
# itera 容器入口：准备数据目录 → 首次启动初始化演示数据 → 启动 uvicorn
set -e

DATA_DIR="${ITERA_DATA_DIR:-/data}"
DB_PATH="${ITERA_DB_PATH:-$DATA_DIR/itera.db}"

mkdir -p "$DATA_DIR" "$(dirname "$DB_PATH")" "${ITERA_UPLOAD_DIR:-$DATA_DIR/uploads}"

if [ "${ITERA_SEED_DEMO:-1}" = "1" ] && [ ! -f "$DB_PATH" ]; then
    echo "[itera] 未发现数据库 $DB_PATH，执行 seed_demo.py 初始化演示数据"
    python seed_demo.py
else
    echo "[itera] 跳过演示数据初始化（ITERA_SEED_DEMO=${ITERA_SEED_DEMO:-1}, db=$DB_PATH）"
fi

exec uvicorn app.main:app \
    --app-dir /app/backend \
    --host "${ITERA_HOST:-0.0.0.0}" \
    --port "${ITERA_PORT:-8000}" \
    --proxy-headers
