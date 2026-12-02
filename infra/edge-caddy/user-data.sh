#!/bin/bash
# Bootstrap for the Sybeez School edge instance (Amazon Linux 2023, arm64, t4g.nano).
# Installs Redis (job queue, rate limits, OAuth state: replaces ElastiCache) and Caddy
# (TLS + reverse proxy: replaces the ALB). Secrets are read from SSM at boot, never baked in.
set -euxo pipefail
REGION=ap-south-1
WAKE_URL="__WAKE_URL__"

# 512 MB swap so a burst can't OOM-kill Redis or Caddy on 0.5 GB RAM
if [ ! -f /swapfile ]; then dd if=/dev/zero of=/swapfile bs=1M count=512; chmod 600 /swapfile; mkswap /swapfile; fi
swapon /swapfile || true; grep -q swapfile /etc/fstab || echo '/swapfile none swap sw 0 0' >> /etc/fstab

dnf install -y redis6

TOKEN=$(curl -sX PUT http://169.254.169.254/latest/api/token -H 'X-aws-ec2-metadata-token-ttl-seconds: 300')
PRIV_IP=$(curl -s -H "X-aws-ec2-metadata-token: $TOKEN" http://169.254.169.254/latest/meta-data/local-ipv4)
REDIS_PW=$(aws ssm get-parameter --region $REGION --name /sybeez-school/edge/redis-password --with-decryption --query Parameter.Value --output text)

cat > /etc/redis6/redis6.d-sybeez.conf <<CONF
bind 127.0.0.1 $PRIV_IP
protected-mode yes
port 6379
requirepass $REDIS_PW
maxmemory 96mb
maxmemory-policy noeviction
appendonly yes
appendfsync everysec
dir /var/lib/redis6
CONF
chown root:redis6 /etc/redis6/redis6.d-sybeez.conf; chmod 640 /etc/redis6/redis6.d-sybeez.conf
grep -q 'redis6.d-sybeez.conf' /etc/redis6/redis6.conf || echo 'include /etc/redis6/redis6.d-sybeez.conf' >> /etc/redis6/redis6.conf
systemctl enable --now redis6
unset REDIS_PW

# Caddy with the Route 53 DNS module (official build service)
if [ ! -x /usr/local/bin/caddy ]; then
  curl -fsSL -o /usr/local/bin/caddy 'https://caddyserver.com/api/download?os=linux&arch=arm64&p=github.com%2Fcaddy-dns%2Froute53'
  chmod 755 /usr/local/bin/caddy
fi
id caddy >/dev/null 2>&1 || useradd --system --home /var/lib/caddy --create-home --shell /sbin/nologin caddy
mkdir -p /etc/caddy
setcap cap_net_bind_service=+ep /usr/local/bin/caddy
cat > /etc/caddy/env <<ENV
WAKE_URL=$WAKE_URL
AWS_REGION=$REGION
ENV
cat > /etc/systemd/system/caddy.service <<'UNIT'
[Unit]
Description=Caddy (Sybeez School edge)
After=network-online.target
Wants=network-online.target
[Service]
User=caddy
Group=caddy
EnvironmentFile=/etc/caddy/env
ExecStart=/usr/local/bin/caddy run --environ --config /etc/caddy/Caddyfile --adapter caddyfile
ExecReload=/usr/local/bin/caddy reload --config /etc/caddy/Caddyfile --adapter caddyfile --force
TimeoutStopSec=5s
LimitNOFILE=1048576
AmbientCapabilities=CAP_NET_BIND_SERVICE
Restart=always
[Install]
WantedBy=multi-user.target
UNIT
# Caddyfile is written by the launcher below this line
