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

STAGE="$(mktemp -d)"
trap 'rm -rf "$STAGE"' EXIT
tar xzf "$ARCHIVE" -C "$STAGE"
[ -f "$STAGE/app.tar.gz" ] && [ -f "$STAGE/parsehub-admin.db" ] || { echo "归档结构不正确（缺 app.tar.gz / 数据库）" >&2; exit 1; }

# 读清单
COMPOSE=compose.deploy.yaml; SVC=parsehub-api; SRC_PORT=8000
if [ -f "$STAGE/MANIFEST" ]; then
  . "$STAGE/MANIFEST"
  COMPOSE="${compose:-$COMPOSE}"; SVC="${service:-$SVC}"; SRC_PORT="${host_port:-$SRC_PORT}"
fi

echo "[1/5] 解包到 $TARGET …"
mkdir -p "$TARGET"
tar xzf "$STAGE/app.tar.gz" -C "$TARGET"
[ -f "$TARGET/$COMPOSE" ] || COMPOSE=compose.deploy.yaml
[ -f "$TARGET/$COMPOSE" ] || { echo "解包后未找到 $COMPOSE" >&2; exit 1; }
[ -f "$TARGET/.env" ] || { echo "归档缺少 .env" >&2; exit 1; }
chmod 600 "$TARGET/.env"
cd "$TARGET"

# ---- 端口冲突检查（应用只绑 127.0.0.1，不影响其他公网服务）----
PORT="${NEWPORT:-$SRC_PORT}"
is_busy() { ss -ltn 2>/dev/null | grep -qE "(127\.0\.0\.1|0\.0\.0\.0|\*|\[::\]):$1[[:space:]]"; }
echo "[2/5] 检查端口 $PORT …"
if is_busy "$PORT" && [ -z "$NEWPORT" ]; then
  echo "⚠️  127.0.0.1:$PORT 已被占用："
  ss -ltnp 2>/dev/null | grep -E ":$PORT[[:space:]]" || true
  echo "  换个空闲端口重跑，例如： $0 --archive $ARCHIVE --port 8090 ${DOMAIN:+--domain $DOMAIN}"
  exit 1
fi
# 改 docker 主机映射端口 + 同步 .env 的 PARSEHUB_PORT（若存在）
sed -i -E "s|127\.0\.0\.1:[0-9]+:8000|127.0.0.1:$PORT:8000|" "$COMPOSE"
if grep -q '^PARSEHUB_PORT=' .env; then sed -i -E "s|^PARSEHUB_PORT=.*|PARSEHUB_PORT=$PORT|" .env; fi
echo "  应用将监听 127.0.0.1:$PORT"

echo "[3/5] 构建镜像（首次约数分钟）…"
docker compose -f "$COMPOSE" build

echo "[4/5] 恢复加密数据库到数据卷…"
docker compose -f "$COMPOSE" run --rm -T "$SVC" sh -c 'cat > /data/parsehub-admin.db' < "$STAGE/parsehub-admin.db"

echo "[5/5] 启动并等待健康检查…"
docker compose -f "$COMPOSE" up -d
i=0; HEALTHY=0
while [ "$i" -lt 30 ]; do
  if curl -fsS "http://127.0.0.1:$PORT/health/live" >/dev/null 2>&1; then HEALTHY=1; break; fi
  i=$((i + 1)); sleep 2
done
if [ "$HEALTHY" = 1 ]; then
  echo "✅ 应用已在 http://127.0.0.1:$PORT 健康运行。"
else
  echo "⚠️  未在预期时间内健康，请查看： docker compose -f $COMPOSE logs --tail=200 $SVC" >&2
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
    echo "   → 把其中的 proxy_pass 改成 http://127.0.0.1:$PORT，或删除旧块后改用下面的新块。"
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
    echo "⚠️  Caddyfile 里已出现 $DOMAIN，请确认没有重复 site 块，并把 reverse_proxy 指到 127.0.0.1:$PORT。"
  else
    echo "把下面这段追加到 /etc/caddy/Caddyfile（Caddy 会自动申请 TLS），然后 sudo systemctl reload caddy："
    CADDY_BLOCK "$DOM" "$PORT" | sed 's/^/  /'
  fi
else
  if [ -n "$OWN80$OWN443" ]; then
    echo "⚠️  80/443 被非 nginx/caddy 的程序占用："
    echo "$OWN80$OWN443" | sed 's/^/  /'
    echo "   若要用同一域名对外，需让它反代到 127.0.0.1:$PORT，或改用它自己的反代配置。"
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
