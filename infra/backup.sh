#!/bin/sh
# Nightly database backup (runs in the `backup` service). Keeps BACKUP_KEEP_DAYS days of dumps in /backups.
# Restore with infra/restore.sh. Copy /backups off the server too: a backup on the same disk is not enough.
set -eu
: "${BACKUP_AT:=02:30}"            # local server time
: "${BACKUP_KEEP_DAYS:=14}"
mkdir -p /backups
echo "backup service: daily at ${BACKUP_AT}, keeping ${BACKUP_KEEP_DAYS} days"
while true; do
  if [ "$(date +%H:%M)" = "${BACKUP_AT}" ] || [ "${BACKUP_NOW:-0}" = "1" ]; then
    f="/backups/patwa-$(date +%Y%m%d-%H%M).dump"
    echo "$(date -Iseconds) dumping to ${f}"
    if pg_dump -h db -U "${POSTGRES_USER}" -d "${POSTGRES_DB}" -Fc -f "${f}.part"; then
      mv "${f}.part" "${f}"
      echo "$(date -Iseconds) done: $(du -h "${f}" | cut -f1)"
    else
      rm -f "${f}.part"
      echo "$(date -Iseconds) BACKUP FAILED" >&2
    fi
    find /backups -name 'patwa-*.dump' -mtime +"${BACKUP_KEEP_DAYS}" -delete
    [ "${BACKUP_NOW:-0}" = "1" ] && exit 0
    sleep 61
  fi
  sleep 30
done
