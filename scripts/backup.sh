#!/bin/sh
# Раз в сутки сохраняет копию базы в /backups и удаляет копии старше KEEP_DAYS дней.
# Старые копии удаляются только после удачной новой.
umask 077
DIR=${BACKUP_DIR:-/backups}
KEEP=${KEEP_DAYS:-14}
rm -f "$DIR"/.new-*

while true; do
    if [ -z "$(find "$DIR" -name 'bot-*.sql.gz' -mmin -1430)" ]; then
        name="bot-$(date -u +%Y-%m-%d_%H-%M).sql.gz"
        if pg_dump --clean --if-exists --compress=6 --file="$DIR/.new-$name" && mv "$DIR/.new-$name" "$DIR/$name"; then
            echo "Копия сохранена: $name"
            find "$DIR" -name 'bot-*.sql.gz' -mtime "+$KEEP" -delete
        else
            rm -f "$DIR/.new-$name"
            echo "ОШИБКА: копия базы не создана, повтор через 10 минут" >&2
        fi
    fi
    sleep 600
done
