#!/usr/bin/env bash
# 把服务器更新到 GitHub 上 main 的最新版本并重启（持续部署 CD 用）
#   谁会运行它：
#     1. 开机时：systemd 服务 cradle-update（deploy/cradle-update.service）自动运行 → 关机期间合并的改动，开机就用上
#     2. 合并到 main、CI 通过后：GitHub Actions 的 Deploy 工作流通过 AWS SSM 让正在运行的服务器执行它
#     3. 手动：cd ~/cradle && deploy/update.sh
#   做什么：拉 main（只接受“快进”，服务器上有人改过文件就停下）→ 改好访问地址（sslip.io 时）
#           → 构建并重启（数据在 Docker 卷里不受影响）→ 删掉旧的悬空镜像，免得硬盘被占满
#           → 体检（deploy/check.sh：健康 + 安全响应头；不过就以失败结束，Deploy 工作流标红）
set -euo pipefail
cd "$(dirname "$0")/.."

# 开机更新和 GitHub 触发的更新同时到来时，排队一个一个做
exec 9>/tmp/cradle-update.lock
flock 9

before=$(git rev-parse --short HEAD)
git fetch --quiet origin main
git merge --ff-only --quiet origin/main
after=$(git rev-parse --short HEAD)
if [[ "$before" == "$after" ]]; then
  echo "code: already at $after"
else
  echo "code: $before -> $after"
  git log --oneline "$before..$after"
fi

deploy/set-address.sh --no-restart

# 构建失败时 set -e 会在这里停下，原来的容器继续运行
docker compose up --build --detach --wait --remove-orphans

# Caddyfile 是从硬盘挂进 proxy 容器的单个文件，不在镜像里：它变了，compose 不会重建 proxy，
# 而且 git 更新文件会换成一个新文件，正在运行的容器还挂着旧的那个 → 新的响应头不生效。
# 11/20 发现：CSP、Permissions-Policy 合并后线上一直没有，直到重建 proxy。所以它变了就重建 proxy
if [[ "$before" != "$after" ]] && ! git diff --quiet "$before" "$after" -- deploy/Caddyfile; then
  echo "deploy/Caddyfile changed: recreating proxy"
  docker compose up --detach --wait --force-recreate proxy
fi
docker image prune --force > /dev/null

echo "running $after at $(grep -E '^APP_URL=' .env | cut -d= -f2-)"
deploy/check.sh
