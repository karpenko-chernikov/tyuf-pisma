#!/usr/bin/env bash
set -euo pipefail
cd /var/www/tyuf-pisma
docker system prune -af || true
docker builder prune -af || true
df -h / || true
git fetch origin main
git reset --hard origin/main
docker build -t tyuf-pisma .
docker stop tyuf-pisma 2>/dev/null || true
docker rm tyuf-pisma 2>/dev/null || true
docker run --name tyuf-pisma \
  --restart unless-stopped \
  -p 127.0.0.1:8010:8000 \
  -v /var/www/tyuf-pisma/.env:/app/.env:ro \
  -v /var/www/tyuf-pisma/data:/app/data \
  -d tyuf-pisma
docker image prune -f || true
df -h / || true
