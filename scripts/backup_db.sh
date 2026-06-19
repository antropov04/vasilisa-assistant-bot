#!/bin/bash
set -euo pipefail

set -a
source ~/projects/assistant-bot/.env
set +a
BUCKET="${S3_BUCKET}"
DATE=$(date +%F)
TMP="/tmp/vasilisa-db-${DATE}.sql.gz"

# Дамп БД из контейнера + gzip
docker exec assistant_postgres pg_dump -U bot assistant | gzip > "$TMP"

# Загрузка в S3
aws s3 cp "$TMP" "s3://${BUCKET}/backups/db-${DATE}.sql.gz"

# Удалить временный файл
rm -f "$TMP"

# Чистка бэкапов старше 30 дней
CUTOFF=$(date -d '30 days ago' +%F)
aws s3 ls "s3://${BUCKET}/backups/" | awk '{print $4}' | while read f; do
  fdate=$(echo "$f" | grep -oP '\d{4}-\d{2}-\d{2}' || true)
  if [ -n "$fdate" ] && [ "$fdate" \< "$CUTOFF" ]; then
    aws s3 rm "s3://${BUCKET}/backups/$f"
  fi
done

# Бэкап файла правды (notes)
aws s3 cp ~/projects/assistant-bot/VASILISA_NOTES_REDESIGN.md "s3://${BUCKET}/backups/notes-${DATE}.md"

echo "Backup OK: db-${DATE}.sql.gz"
