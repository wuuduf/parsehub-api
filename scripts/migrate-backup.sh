#!/usr/bin/env sh
# ParseHub 迁移备份脚本 —— 在【旧 VPS】上运行。
# 产出一个自包含归档（源码 + .env + compose + 加密数据库的一致性快照 + 部署脚本），
# 可直接 scp 到新机用 migrate-deploy.sh 一键恢复。
#
# 用法:
#   sh scripts/migrate-backup.sh                 # 默认项目目录 /opt/parsehub-api，输出到当前目录
#   APP_DIR=/opt/parsehub-api OUT_DIR=/root sh scripts/migrate-backup.sh
set -eu
umask 077

APP_DIR="${APP_DIR:-/opt/parsehub-api}"
OUT_DIR="${OUT_DIR:-$PWD}"
SVC=parsehub-api
TS="$(date +%Y%m%d-%H%M%S)"

[ -d "$APP_DIR" ] || { echo "找不到项目目录 ${APP_DIR}（用 APP_DIR=/path 指定）" >&2; exit 1; }
cd "$APP_DIR"

if [ -f compose.deploy.yaml ]; then COMPOSE=compose.deploy.yaml
elif [ -f compose.prod.yaml ]; then COMPOSE=compose.prod.yaml
else echo "未找到 compose.deploy.yaml / compose.prod.yaml" >&2; exit 1; fi

command -v docker >/dev/null 2>&1 || { echo "未找到 docker" >&2; exit 1; }

command -v python3 >/dev/null 2>&1 || { echo "请先安装 Python 3（含 sqlite3 标准库）" >&2; exit 1; }

STAGE="$(mktemp -d)"
trap 'rm -rf "$STAGE"' EXIT

echo "[1/4] 生成管理数据库一致性快照…"
# Compose resolves the service's actual volume even when the application is stopped.
# SQLite backup reads a consistent snapshot including committed WAL frames.
docker compose -f "$COMPOSE" run --no-deps --rm -T "$SVC" python -c '
import os, sqlite3, sys, tempfile
from pathlib import Path
source = Path(os.environ.get("PARSEHUB_ADMIN_DB_PATH", "/data/parsehub-admin.db"))
with tempfile.TemporaryDirectory() as work:
    target = Path(work) / "snapshot.db"
    src = sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)
    dst = sqlite3.connect(target)
    src.backup(dst)
    if dst.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
        raise RuntimeError("database integrity check failed")
    dst.close()
    src.close()
    with target.open("rb") as snapshot:
        import shutil
        shutil.copyfileobj(snapshot, sys.stdout.buffer)
' > "$STAGE/parsehub-admin.db"
[ -s "$STAGE/parsehub-admin.db" ] || { echo "数据库快照为空，终止" >&2; exit 1; }

echo "[2/4] 打包项目文件（含 .env 与 ${COMPOSE}）…"
tar czf "$STAGE/app.tar.gz" \
  --exclude=.git --exclude=.venv --exclude=.bootstrap-venv --exclude=node_modules \
  --exclude=__pycache__ --exclude='*.pyc' --exclude=data --exclude=backups \
  --exclude='*.tar.gz' --exclude='*.tgz' --exclude=.pytest_cache --exclude=.mypy_cache \
  --exclude=.ruff_cache -C "$APP_DIR" .

echo "[3/4] 写入清单与恢复脚本…"
docker compose -f "$COMPOSE" config --format json > "$STAGE/config.json"
HOST_PORT="$(python3 - "$STAGE/config.json" "$SVC" <<'PYTHON'
import json, sys
with open(sys.argv[1]) as config:
    ports = json.load(config)["services"][sys.argv[2]].get("ports", [])
published = {str(p["published"]) for p in ports if p.get("target") == 8000
             and p.get("protocol", "tcp") == "tcp" and p.get("published")}
if len(published) != 1 or not next(iter(published)).isdecimal():
    sys.exit("无法确定容器 8000/tcp 对应的宿主端口")
print(published.pop())
PYTHON
)"
rm "$STAGE/config.json"
{
  echo "manifest_version=2"
  echo "created=$TS"
  echo "source_host=$(hostname)"
  echo "compose=$COMPOSE"
  echo "service=$SVC"
  echo "host_port=$HOST_PORT"
} > "$STAGE/MANIFEST"
# 把恢复脚本放到归档根部，新机解包即可用，无需访问私有仓库。
if [ -f "$APP_DIR/scripts/migrate-deploy.sh" ]; then
  cp "$APP_DIR/scripts/migrate-deploy.sh" "$STAGE/migrate-deploy.sh"
fi

echo "[4/4] 生成归档…"
OUT="$OUT_DIR/parsehub-migrate-$TS.tar.gz"
tar czf "$OUT" -C "$STAGE" .
chmod 600 "$OUT"

echo
echo "✅ 完成：$OUT"
echo "⚠️  归档含 .env(TOKEN_SECRET 等密钥) 与加密数据库，请只通过安全渠道传输、勿公开或入库。"
echo "下一步：scp \"$OUT\" 到新机，然后："
echo "    tar xzf $(basename "$OUT") ./migrate-deploy.sh && sh migrate-deploy.sh --archive $(basename "$OUT") --domain 你的域名"
