#!/bin/sh
set -e
python scripts/seed_orgs_json.py \
  scripts/tula_tyuf_2026.json \
  scripts/buryatia_tyuf.json \
  scripts/voronezh_mostyuf.json \
  scripts/minsk_tyuf.json \
  scripts/spb_zonal_tyuf_2026.json \
  scripts/staraya_russa_gymnasium.json \
  || echo "seed_orgs_json skipped"
python scripts/seed_karandash_schools.py \
  || echo "seed_karandash_schools skipped"
python scripts/seed_mostyuf_coaches.py \
  || echo "seed_mostyuf_coaches skipped"
python scripts/sync_center_leaders.py \
  || echo "sync_center_leaders skipped"
exec uvicorn app.main:app --host 0.0.0.0 --port 8000
