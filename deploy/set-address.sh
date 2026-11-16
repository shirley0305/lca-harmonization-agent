#!/usr/bin/env bash
# 服务器重新开机后运行：EC2 没有固定 IP 时，每次开机公网 IP 都会变，访问地址要跟着改。
#   cd ~/cradle && deploy/set-address.sh
#   deploy/set-address.sh --no-restart   只改 .env，不重启（deploy/update.sh 用它，之后自己重启）
# 做三件事：问 EC2 本机现在的公网 IP → 把 .env 里的 SITE_ADDRESS、APP_URL 改成 <IP>.sslip.io → 重启受影响的容器
# 只用于 sslip.io 地址；以后换成自己的域名后就不需要它了（脚本会拒绝改写自己的域名）
set -euo pipefail
cd "$(dirname "$0")/.."

[[ -f .env ]] || { echo ".env not found in $(pwd)"; exit 1; }
current=$(grep -E '^SITE_ADDRESS=' .env | cut -d= -f2- || true)
if [[ -n "$current" && "$current" != *.sslip.io ]]; then
  echo "SITE_ADDRESS is $current (not an sslip.io address): nothing to do"
  exit 0
fi

# EC2 实例元数据（IMDSv2）：只有这台机器自己能访问的地址，先拿一个短期 token 再问
token=$(curl -sf -X PUT http://169.254.169.254/latest/api/token \
  -H "X-aws-ec2-metadata-token-ttl-seconds: 60")
ip=$(curl -sf -H "X-aws-ec2-metadata-token: $token" \
  http://169.254.169.254/latest/meta-data/public-ipv4)
[[ "$ip" =~ ^[0-9]+(\.[0-9]+){3}$ ]] || { echo "could not read the public IP (got: $ip)"; exit 1; }

host="${ip//./-}.sslip.io"
if [[ "$current" == "$host" ]]; then
  echo "address unchanged: https://$host"
else
  sed -i "s|^SITE_ADDRESS=.*|SITE_ADDRESS=$host|; s|^APP_URL=.*|APP_URL=https://$host|" .env
  echo "address changed: $current -> $host"
fi

[[ "${1:-}" == "--no-restart" ]] && exit 0

# 环境变量变了的容器（proxy、backend）会被重建；数据在卷里不受影响
docker compose up --detach --wait
echo "open https://$host  (the certificate for a new address takes up to a minute)"
