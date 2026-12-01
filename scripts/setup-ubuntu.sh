#!/usr/bin/env bash
# Cai POV Video Factory tren Ubuntu 22.04/24.04 (VM Proxmox). Chay lai nhieu lan van an toan.
#   cd ~/pov-video-factory && bash scripts/setup-ubuntu.sh
set -euo pipefail

APP_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$APP_DIR"
say() { printf '\n\033[1;33m==> %s\033[0m\n' "$*"; }

if [ "$(id -u)" -eq 0 ]; then SUDO=""; else SUDO="sudo"; fi

say "1/5 Cập nhật hệ thống + gói cơ bản"
$SUDO apt-get update -y
$SUDO apt-get install -y ca-certificates curl git openssl qemu-guest-agent
$SUDO systemctl enable --now qemu-guest-agent || true

say "2/5 Docker"
if ! command -v docker >/dev/null 2>&1; then
  curl -fsSL https://get.docker.com | $SUDO sh
fi
$SUDO systemctl enable --now docker
if [ -n "$SUDO" ] && ! id -nG "$USER" | grep -qw docker; then
  $SUDO usermod -aG docker "$USER"
  echo "Đã thêm $USER vào nhóm docker (có hiệu lực từ lần đăng nhập sau)."
fi
DOCKER="$SUDO docker"
$DOCKER compose version >/dev/null

say "3/5 File .env (mật khẩu đăng nhập web)"
if [ ! -f .env ]; then
  cp .env.example .env
  PASS="$(openssl rand -base64 18 | tr -d '/+=' | cut -c1-20)"
  sed -i "s/^APP_PASSWORD=.*/APP_PASSWORD=${PASS}/" .env
  chmod 600 .env
  echo "Đã tạo .env — tài khoản đăng nhập web: admin / ${PASS}"
  echo "(xem lại bất cứ lúc nào: grep APP_PASSWORD $APP_DIR/.env)"
else
  echo ".env đã có, giữ nguyên."
fi
mkdir -p data

say "4/5 Build + chạy container"
$DOCKER compose up -d --build

say "5/5 Kiểm tra"
for i in $(seq 1 30); do
  if curl -fsS http://127.0.0.1:8000/healthz >/dev/null 2>&1; then
    echo "App chạy OK: http://$(hostname -I | awk '{print $1}'):8000"
    if command -v tailscale >/dev/null 2>&1; then
      TS_IP="$(tailscale ip -4 2>/dev/null | head -1 || true)"
      [ -n "$TS_IP" ] && echo "Qua Tailscale:  http://${TS_IP}:8000  hoặc  http://$(hostname):8000"
    fi
    $DOCKER compose exec -T pov-video-factory ffmpeg -version | head -1
    exit 0
  fi
  sleep 2
done
echo "App chưa trả lời sau 60 giây. Xem log:  $DOCKER compose logs --tail 100"
exit 1
