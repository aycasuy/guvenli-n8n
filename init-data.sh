#!/bin/bash
# Postgres ilk kez başlarken bir kez çalışır.
# Amaç: n8n'in superuser ile değil, yalnızca kendi veritabanında yetkili
# ayrı bir kullanıcıyla bağlanması (en az yetki ilkesi).
set -e

if [ -n "${POSTGRES_NON_ROOT_USER:-}" ] && [ -n "${POSTGRES_NON_ROOT_PASSWORD:-}" ]; then
  psql -v ON_ERROR_STOP=1 \
       -v app_user="$POSTGRES_NON_ROOT_USER" \
       -v app_pass="$POSTGRES_NON_ROOT_PASSWORD" \
       -v db="$POSTGRES_DB" \
       --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<-'EOSQL'
	CREATE USER :"app_user" WITH PASSWORD :'app_pass';
	GRANT ALL PRIVILEGES ON DATABASE :"db" TO :"app_user";
	GRANT CREATE ON SCHEMA public TO :"app_user";
EOSQL
else
  echo "HATA: POSTGRES_NON_ROOT_USER / POSTGRES_NON_ROOT_PASSWORD tanımlı değil." >&2
  exit 1
fi
