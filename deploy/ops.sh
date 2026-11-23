#!/usr/bin/env bash
# 服务器日常运维。GitHub Actions 的 Operations 工作流经 AWS SSM 调用它，也可以在服务器上（Session Manager）手动运行
#   deploy/ops.sh status                    版本、运行时间、硬盘、容器、最近的备份，最后体检（deploy/check.sh）
#   deploy/ops.sh logs [服务] [行数]         最近的日志：服务 = all（默认）/ backend / frontend / db / proxy；行数 1–2000，默认 100
#   deploy/ops.sh backup                    数据库备份（pg_dump）→ ~/backups/，只留最新 7 份
#   deploy/ops.sh verify-backup             把最新一份备份恢复到一个临时数据库，和正在用的库对照各表行数，再删掉临时库
# 只接受这几个固定动作：工作流不能借它在服务器上运行任意命令
# 备份目录可用 BACKUP_DIR 改（CI 用）；docker compose 用哪份配置由 .env 的 COMPOSE_FILE 决定（服务器上是生产配置）
# shellcheck disable=SC2012  # 备份文件名是固定格式（cradle-日期-时间.dump），用 ls -t 按时间挑最新的是安全的
set -euo pipefail
cd "$(dirname "$0")/.."

backup_dir=${BACKUP_DIR:-$HOME/backups}
keep=7
restore_db=cradle_restore_check   # verify-backup 用的临时数据库，用完就删
# 对照行数的表：研究、清单、审核结果、因子库、用户
tables=(project datapoint activity ef_mapping audit_log emission_factor app_user)

usage() {
  sed -n '2,7p' "$0" | sed 's/^# \{0,1\}//'
}

status() {
  echo "== version"
  git log -1 --format='%h %s (%cd)' --date=format:'%Y-%m-%d %H:%M'
  echo
  echo "== server"
  uptime
  df -h /
  echo
  echo "== docker disk use"
  docker system df
  echo
  echo "== containers"
  docker compose ps --format 'table {{.Service}}\t{{.Status}}'
  echo
  echo "== backups ($backup_dir)"
  ls -lh "$backup_dir" 2>/dev/null | tail -n +2 || true
  echo
  echo "== check"
  deploy/check.sh
}

logs() {
  local service=$1 lines=$2
  case "$service" in
    all|backend|frontend|db|proxy) ;;
    *) echo "unknown service: $service (all, backend, frontend, db, proxy)"; exit 2 ;;
  esac
  if ! [[ "$lines" =~ ^[0-9]+$ ]] || (( lines < 1 || lines > 2000 )); then
    echo "lines must be a number from 1 to 2000 (got: $lines)"; exit 2
  fi
  local args=(logs --no-color --timestamps --tail "$lines")
  if [[ "$service" != all ]]; then args+=("$service"); fi
  docker compose "${args[@]}"
}

backup() {
  mkdir -p "$backup_dir"
  local file
  file="$backup_dir/cradle-$(date -u +%Y%m%d-%H%M%S).dump"
  trap 'rm -f "$file.part"' EXIT
  # custom 格式：压缩过，pg_restore 能挑着恢复；数据库在容器里，经 docker compose exec 运行
  docker compose exec -T db pg_dump -U lca -d lca --format=custom > "$file.part"
  # 文件能被 pg_restore 读出目录、而且有表数据，才算备份成功
  local parts
  parts=$(docker compose exec -T db pg_restore --list < "$file.part" | grep -c ' TABLE DATA ' || true)
  (( parts > 0 )) || { echo "backup looks empty: no table data in it"; exit 1; }
  mv "$file.part" "$file"
  trap - EXIT
  echo "backup written: $file ($(du -h "$file" | cut -f1), $parts tables with data)"
  # 只留最新 $keep 份
  ls -1t "$backup_dir"/cradle-*.dump | tail -n +$((keep + 1)) | xargs -r rm --
  echo
  ls -lh "$backup_dir"
}

count_rows() {  # 数据库 表
  docker compose exec -T db psql -U lca -d "$1" -tAc "select count(*) from $2"
}

verify_backup() {
  local latest
  latest=$(ls -1t "$backup_dir"/cradle-*.dump 2>/dev/null | head -1 || true)
  [[ -n "$latest" ]] || { echo "no backup in $backup_dir: run backup first"; exit 1; }
  echo "restoring $latest into a temporary database"

  drop_tmp() { docker compose exec -T db dropdb -U lca --if-exists "$restore_db" > /dev/null 2>&1 || true; }
  trap drop_tmp EXIT
  drop_tmp
  docker compose exec -T db createdb -U lca "$restore_db"
  docker compose exec -T db pg_restore -U lca -d "$restore_db" --no-owner --exit-on-error < "$latest"

  local live_version restored_version
  live_version=$(docker compose exec -T db psql -U lca -d lca -tAc "select version_num from alembic_version")
  restored_version=$(docker compose exec -T db psql -U lca -d "$restore_db" -tAc "select version_num from alembic_version")
  echo
  printf '%-18s %10s %10s\n' table restored live
  for t in "${tables[@]}"; do
    printf '%-18s %10s %10s\n' "$t" "$(count_rows "$restore_db" "$t")" "$(count_rows lca "$t")"
  done
  echo
  echo "database version: restored $restored_version, live $live_version"
  echo "(live rows can be higher if people worked after the backup was taken)"
  echo "restore check passed: the backup can be restored"
}

case "${1:-}" in
  status) status ;;
  logs) logs "${2:-all}" "${3:-100}" ;;
  backup) backup ;;
  verify-backup) verify_backup ;;
  *) usage; exit 2 ;;
esac
