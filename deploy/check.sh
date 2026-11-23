#!/usr/bin/env bash
# 部署后体检：后端健康、安全响应头都在。任何一项不过 → 退出码 1（Deploy 工作流因此标红）
#   deploy/check.sh                    检查 APP_URL（环境变量，或 .env 里那一行）—— 服务器上这样用
#   deploy/check.sh http://localhost   检查指定地址 —— CI、本机试跑
# 谁会运行它：deploy/update.sh 最后一步（每次部署、每次开机）、deploy/ops.sh status、CI 的生产配置冒烟测试
# 为什么要它：11/20 CSP 合并后线上一直没生效，直到手动 curl 才发现。现在每次部署自动查
set -euo pipefail
cd "$(dirname "$0")/.."

url=${1:-${APP_URL:-}}
if [[ -z "$url" && -f .env ]]; then
  url=$(grep -E '^APP_URL=' .env | cut -d= -f2- || true)
fi
[[ -n "$url" ]] || { echo "check: no address (pass one, or set APP_URL)"; exit 1; }
url=${url%/}

# 1. 后端健康（经 proxy → nginx → 后端 → 数据库）。新地址的 HTTPS 证书最多要一分钟才签好，所以最多等 2 分钟
body=""
for _ in $(seq 1 24); do
  body=$(curl -fsS --max-time 5 "$url/api/v1/health" 2>/dev/null) && break
  body=""
  sleep 5
done
if [[ "$body" != *'"ok"'* ]]; then
  echo "FAIL health: $url/api/v1/health did not answer ok within 2 minutes"
  exit 1
fi
echo "ok   health $body"

# 2. 安全响应头（deploy/Caddyfile；NFR-09）。HSTS 只在 https 下有意义，所以只在 https 时查
headers=$(curl -fsS --max-time 10 --head "$url/")
required=(Content-Security-Policy Permissions-Policy X-Frame-Options X-Content-Type-Options Referrer-Policy)
[[ "$url" == https://* ]] && required+=(Strict-Transport-Security)
failed=0
for h in "${required[@]}"; do
  if grep -qi "^$h:" <<<"$headers"; then
    echo "ok   header $h"
  else
    echo "FAIL header $h is missing"
    failed=1
  fi
done
(( failed == 0 )) || exit 1
echo "check passed: $url"
