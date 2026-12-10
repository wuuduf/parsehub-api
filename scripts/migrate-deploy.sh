#!/usr/bin/env sh
# ParseHub 迁移部署脚本 —— 在【新 VPS】上运行。
# 从 migrate-backup.sh 生成的归档恢复：解包源码/.env/compose、恢复加密数据库、
# 构建并启动容器；自动检查端口冲突（可改 docker 映射端口），并按新机上的
# nginx/caddy 现状给出反向代理与域名冲突的解决提示。
#
# 用法:
#   sh migrate-deploy.sh --archive parsehub-migrate-XXXX.tar.gz [--dir /opt/parsehub-api] \
#       [--port 8000] [--domain parse.example.com]
set -eu
umask 077

ARCHIVE=""; TARGET="/opt/parsehub-api"; NEWPORT=""; DOMAIN=""

usage() {
  echo "用法: $0 --archive <迁移包.tar.gz> [--dir /opt/parsehub-api] [--port 8000] [--domain parse.example.com]"
}
while [ $# -gt 0 ]; do
  case "$1" in
    --archive) ARCHIVE="$2"; shift 2 ;;
    --dir) TARGET="$2"; shift 2 ;;
    --port) NEWPORT="$2"; shift 2 ;;
    --domain) DOMAIN="$2"; shift 2 ;;
    -h|--help) usage; exit 0 ;;
    *) echo "未知参数: $1" >&2; usage; exit 1 ;;
  esac
done
[ -n "$ARCHIVE" ] && [ -f "$ARCHIVE" ] || { echo "缺少有效的 --archive" >&2; usage; exit 1; }

command -v docker >/dev/null 2>&1 || { echo "请先安装 Docker： curl -fsSL https://get.docker.com | sh" >&2; exit 1; }
docker compose version >/dev/null 2>&1 || { echo "缺少 docker compose 插件" >&2; exit 1; }

command -v python3 >/dev/null 2>&1 || { echo "请先安装 Python 3（含 sqlite3 标准库）" >&2; exit 1; }

STAGE="$(mktemp -d)"
trap 'rm -rf "$STAGE"' EXIT
tar xzf "$ARCHIVE" -C "$STAGE"
[ -f "$STAGE/app.tar.gz" ] && [ -f "$STAGE/parsehub-admin.db" ] || { echo "归档结构不正确（缺 app.tar.gz / 数据库）" >&2; exit 1; }

# 读清单
COMPOSE=compose.deploy.yaml; SVC=parsehub-api; SRC_PORT=8000; VERSION=1
if [ -f "$STAGE/MANIFEST" ]; then
  VERSION="$(sed -n 's/^manifest_version=//p' "$STAGE/MANIFEST")"
  archived_compose="$(sed -n 's/^compose=//p' "$STAGE/MANIFEST")"
  case "$archived_compose" in compose.deploy.yaml|compose.prod.yaml) COMPOSE="$archived_compose" ;; *) echo '归档 Compose 文件名无效' >&2; exit 1 ;; esac
  SRC_PORT="$(sed -n 's/^host_port=//p' "$STAGE/MANIFEST")"
fi

echo "[1/5] 校验归档与目标配置…"
# Match Compose's default project name when no explicit name was configured.
TARGET="$(python3 -c 'import os,sys; print(os.path.realpath(sys.argv[1]))' "$TARGET")"
APP="$STAGE/project/$(basename "$TARGET")"
mkdir -p "$APP"
# The private staging parent protects the archive. Keep ordinary source files
# readable by the non-root application user in locally built images.
(umask 022 && tar xzf "$STAGE/app.tar.gz" -C "$APP")
[ -f "$APP/$COMPOSE" ] || { echo "归档缺少 $COMPOSE" >&2; exit 1; }
[ -f "$APP/.env" ] || { echo "归档缺少 .env" >&2; exit 1; }

ensure_stopped() (
  cd "$1"
  running="$(docker compose -f "$2" ps --status running -q "$SVC")"
  if [ -n "$running" ]; then
    echo "请先停止目标项目的 ${SVC}，再恢复数据库。" >&2
    exit 1
  fi
)
if [ -d "$TARGET" ]; then
  # A previous deployment may have used an explicit Compose project name.
  running="$(docker ps -q --filter "label=com.docker.compose.project.working_dir=$TARGET" \
    --filter "label=com.docker.compose.service=$SVC")"
  [ -z "$running" ] || { echo "请先停止目标项目的 ${SVC}，再恢复数据库。" >&2; exit 1; }
fi
OLD_COMPOSE=""
for existing in compose.deploy.yaml compose.prod.yaml compose.yaml compose.yml docker-compose.yaml docker-compose.yml; do
  if [ -f "$TARGET/$existing" ]; then OLD_COMPOSE="$existing"; break; fi
done
project="${COMPOSE_PROJECT_NAME:-}"
if [ -z "$project" ]; then
  project="$(docker ps -a --filter "label=com.docker.compose.project.working_dir=$TARGET" \
    --filter "label=com.docker.compose.service=$SVC" --format '{{.Label "com.docker.compose.project"}}' | sort -u)"
fi
if [ -n "$OLD_COMPOSE" ]; then
  if [ -n "$project" ]; then export COMPOSE_PROJECT_NAME="$project"; fi
  (cd "$TARGET" && docker compose -f "$OLD_COMPOSE" config --format json) > "$STAGE/original.json"
  project="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["name"])' "$STAGE/original.json")"
elif [ -z "$project" ]; then
  project="$(basename "$TARGET" | tr '[:upper:]' '[:lower:]' | sed -E 's/[^a-z0-9_-]//g; s/^[-_]+//')"
fi
case "$project" in ""|*[!a-z0-9_-]*|-*|_*) echo "目标 Compose 项目标识不明确，请指定 COMPOSE_PROJECT_NAME" >&2; exit 1 ;; esac
export COMPOSE_PROJECT_NAME="$project"
if [ -n "$OLD_COMPOSE" ]; then ensure_stopped "$TARGET" "$OLD_COMPOSE"; fi
other_dirs="$(docker ps -a --filter "label=com.docker.compose.project=$project" \
  --filter "label=com.docker.compose.service=$SVC" --format '{{.Label "com.docker.compose.project.working_dir"}}')"
if [ -n "$other_dirs" ] && printf '%s\n' "$other_dirs" | grep -Fvxq -- "$TARGET"; then
  echo "目标项目名已被其他部署目录使用，请核对 COMPOSE_PROJECT_NAME" >&2; exit 1
fi

PORT="${NEWPORT:-$SRC_PORT}"
if [ -z "$NEWPORT" ] && [ "$VERSION" != 2 ] && [ "$SRC_PORT" = 8000 ]; then
  # Old backups recorded 8000 whenever the mapping contained interpolation.
  (cd "$APP" && unset PARSEHUB_PORT && docker compose -f "$COMPOSE" config --format json) > "$STAGE/legacy.json"
  PORT="$(python3 - "$STAGE/legacy.json" "$SVC" <<'PYTHON'
import json, sys
ports = json.load(open(sys.argv[1]))["services"][sys.argv[2]].get("ports", [])
published = {str(p["published"]) for p in ports if p.get("target") == 8000
             and p.get("protocol", "tcp") == "tcp" and p.get("published")}
if len(published) != 1:
    sys.exit("旧归档的宿主端口不明确，请使用 --port")
print(published.pop())
PYTHON
)"
fi
echo "[2/5] 检查快照及端口 $PORT …"
python3 - "$STAGE/parsehub-admin.db" "$PORT" <<'PYTHON'
import socket, sqlite3, sys
from pathlib import Path
snapshot = Path(sys.argv[1])
with snapshot.open("rb") as handle:
    if handle.read(16) != b"SQLite format 3\x00":
        sys.exit("无效的 SQLite 快照")
try:
    db = sqlite3.connect(snapshot.as_uri() + "?mode=ro", uri=True)
    if db.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
        sys.exit("数据库快照完整性检查失败")
    db.close()
except sqlite3.DatabaseError as exc:
    sys.exit(f"数据库快照完整性检查失败 ({exc})")
port = sys.argv[2]
if not port.isascii() or not port.isdecimal() or not 1 <= int(port) <= 65535:
    sys.exit("端口无效")
with socket.socket() as sock:
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        sock.bind(("127.0.0.1", int(port)))
        sock.listen(1)
    except OSError as exc:
        sys.exit(f"无法使用 127.0.0.1:{port}，请通过 --port 选择空闲端口 ({exc})")
PYTHON

sed -E "s|127\.0\.0\.1:[0-9]+:8000|127.0.0.1:$PORT:8000|" "$APP/$COMPOSE" > "$STAGE/compose"
cat "$STAGE/compose" > "$APP/$COMPOSE"
sed -E '/^[[:space:]]*(export[[:space:]]+)?(PARSEHUB_PORT|COMPOSE_PROJECT_NAME)[[:space:]]*=/d' "$APP/.env" > "$STAGE/env"
cat "$STAGE/env" > "$APP/.env"
printf '\nPARSEHUB_PORT=%s\nCOMPOSE_PROJECT_NAME=%s\n' "$PORT" "$project" >> "$APP/.env"
chmod 600 "$APP/.env"
export PARSEHUB_PORT="$PORT"
ensure_stopped "$APP" "$COMPOSE"
(cd "$APP" && docker compose -f "$COMPOSE" config --format json) > "$STAGE/rendered.json"
python3 - "$STAGE/rendered.json" "$SVC" "$PORT" "$STAGE/original.json" "$APP" "$TARGET" <<'PYTHON'
import json, sys
from pathlib import Path, PurePosixPath
with open(sys.argv[1]) as config:
    incoming = json.load(config)
    ports = incoming["services"][sys.argv[2]].get("ports", [])
if not any(p.get("target") == 8000 and p.get("protocol", "tcp") == "tcp"
           and str(p.get("published")) == sys.argv[3] for p in ports):
    sys.exit("归档 Compose 的 8000/tcp 映射与恢复端口不符")

def database_location(config, root):
    service = config["services"][sys.argv[2]]
    db = PurePosixPath(service.get("environment", {}).get("PARSEHUB_ADMIN_DB_PATH", "/data/parsehub-admin.db"))
    for mount in sorted(service.get("volumes", []), key=lambda m: len(m["target"]), reverse=True):
        target = PurePosixPath(mount["target"])
        if target != db and target not in db.parents:
            continue
        source = mount.get("source")
        if mount["type"] == "volume" and source:
            return "volume", config["volumes"][source]["name"], str(db.relative_to(target))
        if mount["type"] == "bind" and source:
            path = Path(source)
            if root == path or root in path.parents:
                path = Path(sys.argv[6]) / path.relative_to(root)
            return "bind", str((path / db.relative_to(target)).resolve())
    sys.exit("管理数据库路径缺少持久挂载")

location = database_location(incoming, Path(sys.argv[5]))
if Path(sys.argv[4]).exists():
    with open(sys.argv[4]) as original:
        if database_location(json.load(original), Path(sys.argv[6])) != location:
            sys.exit("归档与原部署指向不同的管理库位置，已停止恢复")
PYTHON

echo "[3/5] 构建镜像…"
(cd "$APP" && docker compose -f "$COMPOSE" build)

echo "[4/5] 安装项目文件并恢复管理数据库…"
cat > "$STAGE/restore-db.py" <<'PYTHON'
import os, shutil, sqlite3, sys, tempfile
from pathlib import Path
target = Path(os.environ.get("PARSEHUB_ADMIN_DB_PATH", "/data/parsehub-admin.db"))
with tempfile.TemporaryDirectory() as work:
    snapshot = Path(work) / "snapshot.db"
    with snapshot.open("wb") as handle:
        shutil.copyfileobj(sys.stdin.buffer, handle)
    with snapshot.open("rb") as handle:
        if handle.read(16) != b"SQLite format 3\x00":
            raise ValueError("invalid SQLite snapshot")
    src = sqlite3.connect(snapshot.as_uri() + "?mode=ro", uri=True)
    if src.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
        raise ValueError("invalid SQLite snapshot")
    target.parent.mkdir(parents=True, exist_ok=True)
    existed = target.exists()
    try:
        dst = sqlite3.connect(target)
        try:
            src.backup(dst)
        finally:
            dst.close()
    except Exception:
        if not existed:
            target.unlink(missing_ok=True)
        raise
    src.close()
PYTHON

python3 - "$APP" "$TARGET" "$STAGE" "$COMPOSE" "$SVC" <<'PYTHON'
import os, shutil, subprocess, sys, tempfile
from pathlib import Path

app, target, stage = map(Path, sys.argv[1:4])
# Keep original entries on the same filesystem until SQLite's backup transaction commits.
target.mkdir(parents=True, exist_ok=True)
work = Path(tempfile.mkdtemp(prefix=".restore-", dir=target))
keep_backup = False
try:
    journal = []
    def install(source, dest):
        if source.is_dir() and not source.is_symlink():
            if not dest.exists():
                dest.mkdir(mode=source.stat().st_mode & 0o777)
                journal.append((dest, None, True))
                dest.chmod(source.stat().st_mode & 0o777)
            if dest.is_symlink() or not dest.is_dir():
                raise ValueError(f"目标目录冲突: {dest}")
            for child in source.iterdir():
                install(child, dest / child.name)
            return
        backup = None
        if dest.is_symlink() or dest.exists():
            if dest.is_dir() and not dest.is_symlink():
                raise ValueError(f"目标文件冲突: {dest}")
            backup = work / source.relative_to(app)
            backup.parent.mkdir(parents=True, exist_ok=True)
            os.replace(dest, backup)
        journal.append((dest, backup, False))
        shutil.copy2(source, dest, follow_symlinks=False)
    try:
        for child in app.iterdir():
            install(child, target / child.name)
        with (stage / "parsehub-admin.db").open("rb") as snapshot:
            subprocess.run(["docker", "compose", "-f", sys.argv[4], "run", "--no-deps", "--rm", "-T",
                            sys.argv[5], "python", "-c", (stage / "restore-db.py").read_text()],
                           cwd=target, stdin=snapshot, check=True)
    except BaseException:
        try:
            for dest, backup, is_dir in reversed(journal):
                if is_dir:
                    dest.rmdir()
                elif backup is not None:
                    os.replace(backup, dest)
                else:
                    dest.unlink(missing_ok=True)
        except OSError:
            keep_backup = True
            print(f"回滚未完成，原文件保存在 {work}", file=sys.stderr)
            raise
        raise
finally:
    if not keep_backup:
        shutil.rmtree(work)
PYTHON
cd "$TARGET"

echo "[5/5] 启动并等待健康检查…"
docker compose -f "$COMPOSE" up -d
i=0; HEALTHY=0
while [ "$i" -lt 30 ]; do
  if curl -fsS "http://127.0.0.1:$PORT/health/ready" >/dev/null 2>&1; then HEALTHY=1; break; fi
  i=$((i + 1)); sleep 2
done
if [ "$HEALTHY" = 1 ]; then
  echo "✅ 应用已在 http://127.0.0.1:$PORT 健康运行。"
else
  echo "⚠️  未在预期时间内健康，请查看： docker compose -f $COMPOSE logs --tail=200 $SVC" >&2
  exit 1
fi

# ---------------- 反向代理 / 域名冲突提示 ----------------
echo
echo "================ 反向代理配置 ================"
NGINX_BLOCK() {
cat <<EOF
server {
    listen 80;
    listen [::]:80;
    server_name $1;
    location / {
        proxy_pass http://127.0.0.1:$2;
        proxy_http_version 1.1;
        proxy_set_header Host \$host;
        proxy_set_header X-Real-IP \$remote_addr;
        proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto \$scheme;
        proxy_buffering off;
        proxy_request_buffering off;
        proxy_read_timeout 300s;
    }
}
EOF
}
CADDY_BLOCK() {
cat <<EOF
$1 {
    encode zstd gzip
    reverse_proxy 127.0.0.1:$2 { flush_interval -1 }
}
EOF
}

DOM="${DOMAIN:-你的域名}"
OWN80="$(ss -ltnp 2>/dev/null | grep -E ':80[[:space:]]' || true)"
OWN443="$(ss -ltnp 2>/dev/null | grep -E ':443[[:space:]]' || true)"
PROXY=none
echo "$OWN80$OWN443" | grep -qi nginx && PROXY=nginx
echo "$OWN80$OWN443" | grep -qi caddy && PROXY=caddy

if [ "$PROXY" = nginx ]; then
  echo "检测到 nginx 正在托管 80/443。"
  HIT=""
  if [ -n "$DOMAIN" ]; then
    HIT="$(grep -rIlE "server_name[^;]*(^|[[:space:]])$DOMAIN([[:space:]]|;)" /etc/nginx 2>/dev/null | grep -v '\.bak' || true)"
  fi
  if [ -n "$HIT" ]; then
    echo "⚠️  已存在 $DOMAIN 的 server 块： $HIT"
    echo "   → 把其中的 proxy_pass 改成 http://127.0.0.1:${PORT}，或删除旧块后改用下面的新块。"
  else
    echo "新增一个 vhost（把域名换成你的），仅新增不影响现有站点："
    echo "  sudo tee /etc/nginx/sites-available/$DOM.conf >/dev/null <<'CONF'"
    NGINX_BLOCK "$DOM" "$PORT" | sed 's/^/  /'
    echo "  CONF"
    echo "  sudo ln -sf /etc/nginx/sites-available/$DOM.conf /etc/nginx/sites-enabled/$DOM.conf 2>/dev/null || true"
  fi
  echo "然后申请证书并重载："
  echo "  sudo nginx -t && sudo systemctl reload nginx"
  echo "  sudo certbot --nginx -d $DOM --redirect"
elif [ "$PROXY" = caddy ]; then
  echo "检测到 caddy 正在托管 80/443。"
  if [ -n "$DOMAIN" ] && grep -rql "$DOMAIN" /etc/caddy 2>/dev/null; then
    echo "⚠️  Caddyfile 里已出现 ${DOMAIN}，请确认没有重复 site 块，并把 reverse_proxy 指到 127.0.0.1:${PORT}。"
  else
    echo "把下面这段追加到 /etc/caddy/Caddyfile（Caddy 会自动申请 TLS），然后 sudo systemctl reload caddy："
    CADDY_BLOCK "$DOM" "$PORT" | sed 's/^/  /'
  fi
else
  if [ -n "$OWN80$OWN443" ]; then
    echo "⚠️  80/443 被非 nginx/caddy 的程序占用："
    echo "$OWN80$OWN443" | sed 's/^/  /'
    echo "   若要用同一域名对外，需让它反代到 127.0.0.1:${PORT}，或改用它自己的反代配置。"
  else
    echo "本机 80/443 空闲。推荐装 Caddy（自动 HTTPS）："
    echo "  # 安装见 https://caddyserver.com/docs/install ，然后 /etc/caddy/Caddyfile 写入："
    CADDY_BLOCK "$DOM" "$PORT" | sed 's/^/  /'
    echo "  sudo systemctl reload caddy"
    echo "  或用 nginx：写好上面的 vhost 后 sudo certbot --nginx -d $DOM"
  fi
fi
echo
echo "最后：把域名 $DOM 的 DNS A/AAAA 记录指向本机公网 IP（灰云/仅解析），证书才能签发。"
echo "迁移完成后，别忘了在旧机停用服务，避免两边同时抓取。"
