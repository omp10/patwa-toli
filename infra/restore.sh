#!/bin/sh
# Restore a dump into the database (DESTROYS the current data). Stop the app services first:
#   docker compose -f docker-compose.prod.yml stop backend marketdata candles analysis trader notifier backtest
#   docker compose -f docker-compose.prod.yml run --rm backup sh /infra/restore.sh /backups/patwa-YYYYMMDD-HHMM.dump
#   docker compose -f docker-compose.prod.yml up -d
set -eu
f="${1:?usage: restore.sh /backups/<file>.dump}"
[ -f "$f" ] || { echo "no such file: $f" >&2; exit 1; }
echo "Restoring ${f} into ${POSTGRES_DB}: current data will be replaced."
psql -h db -U "${POSTGRES_USER}" -d postgres -v ON_ERROR_STOP=1 \
  -c "DROP DATABASE IF EXISTS \"${POSTGRES_DB}\" WITH (FORCE)" -c "CREATE DATABASE \"${POSTGRES_DB}\""
psql -h db -U "${POSTGRES_USER}" -d "${POSTGRES_DB}" -v ON_ERROR_STOP=1 \
  -c "CREATE EXTENSION IF NOT EXISTS timescaledb" -c "SELECT timescaledb_pre_restore()"
pg_restore -h db -U "${POSTGRES_USER}" -d "${POSTGRES_DB}" --no-owner "$f" || echo "(pg_restore reported warnings; check above)"
psql -h db -U "${POSTGRES_USER}" -d "${POSTGRES_DB}" -c "SELECT timescaledb_post_restore()"
echo "Restore finished."
