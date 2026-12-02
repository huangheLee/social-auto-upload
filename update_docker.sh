#!/bin/sh
set -eu

cd "$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)"

changes=$(git status --porcelain --untracked-files=no)
if [ -n "$changes" ]; then
    printf '%s\n' '存在未提交的代码改动。请提交改动或使用 git stash 后再更新。' >&2
    exit 1
fi

docker compose version >/dev/null

printf '%s\n' '正在更新代码…'
git pull --ff-only

printf '%s\n' '正在校验 Docker Compose 配置…'
docker compose config --quiet

printf '%s\n' '正在构建 Web 镜像…'
docker compose build web

printf '%s\n' '正在更新 Web 容器并等待健康检查…'
docker compose up -d --no-build --force-recreate --wait web
docker compose ps web
