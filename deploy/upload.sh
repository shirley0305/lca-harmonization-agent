#!/usr/bin/env bash
# 把本机的代码和公开版因子文件传到服务器（代码还没提交、或服务器上不用 git 时用）
#
#   deploy/upload.sh <服务器 IP> --dry-run   先看看会传哪些文件，不真的传
#   deploy/upload.sh <服务器 IP>             真的传；传到服务器的 ~/cradle/
#
# 传什么：代码、配置、测试用的合成样例（tests/data/）、data/public/（公开版因子，先用 --export-public 生成）
# 不传什么：data/ 下其他所有东西（SIMTech 真实数据、ecoinvent、本机数据库）、.env、.env.prod、
#          开发配置 docker-compose.yml（服务器上只该有生产配置：11/16 没有 .env 时误用了它）、
#          .git、.venv、node_modules、outputs/、scripts/poc/ 和各种缓存
# 服务器上的 .env 不会被覆盖或删除（它在排除列表里）
# 钥匙默认 ~/.ssh/cradle-key.pem，别的位置用 KEY=<路径> deploy/upload.sh ...
set -euo pipefail

host="${1:?usage: deploy/upload.sh <server IP> [--dry-run]}"
key="${KEY:-$HOME/.ssh/cradle-key.pem}"
ssh_cmd="ssh -i $key"
cd "$(dirname "$0")/.."

opts=(-az --delete -v)
if [[ "${2:-}" == "--dry-run" ]]; then
  opts+=(--dry-run)
  echo "== dry run: nothing is copied =="
fi

# 1. 代码（--delete：服务器上多出来的旧文件删掉，排除列表里的除外）
rsync "${opts[@]}" -e "$ssh_cmd" \
  --exclude='.git/' --exclude='.venv/' --exclude='node_modules/' \
  --exclude='/data/' --exclude='/outputs/' --exclude='/scripts/poc/' \
  --exclude='.env' --exclude='.env.prod' --exclude='/docker-compose.yml' \
  --exclude='__pycache__/' --exclude='.pytest_cache/' --exclude='.ruff_cache/' \
  --exclude='frontend/dist/' --exclude='frontend/coverage/' --exclude='frontend/test-results/' \
  --exclude='frontend/playwright-report/' --exclude='*.db' --exclude='.DS_Store' \
  ./ "ubuntu@$host:cradle/"

# 2. 公开版因子（只有这一个 data 子文件夹会上服务器）
if [[ -f data/public/factors.csv ]]; then
  [[ "${2:-}" == "--dry-run" ]] || $ssh_cmd "ubuntu@$host" 'mkdir -p cradle/data/public'
  rsync "${opts[@]}" -e "$ssh_cmd" data/public/ "ubuntu@$host:cradle/data/public/"
else
  echo "data/public/factors.csv not found: run  uv run scripts/import_factors.py --export-public data/public  first"
fi
