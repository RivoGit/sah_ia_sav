#!/usr/bin/env bash
# Essai d'un déploiement qui tourne : site, connexion administrateur, protections, pgAdmin, file de lecture.
# Le mot de passe est lu dans ./secrets et n'est jamais affiché.
set -euo pipefail
cd "$(dirname "$0")/.."
site="${SITE:-http://localhost:${HTTP_PORT:-80}}"
pgadmin="http://127.0.0.1:${PGADMIN_PORT:-5050}"
ok() { echo "OK  $1"; }
fail() { echo "NON $1"; exit 1; }
secret() { cat "$1" 2>/dev/null || sudo cat "$1"; }

page=$(curl -fsS "$site/connexion")
grep -q '<div id="root">' <<<"$page" || fail "la page du site ne s'ouvre pas"
script=$(grep -o '/assets/[^"]*\.js' <<<"$page" | head -1)
curl -fsS --compressed -o /dev/null "$site$script" || fail "le programme du site est introuvable"
ok "site"

[ "$(curl -s -o /dev/null -w '%{http_code}' "$site/assets/absent.js")" = 404 ] || fail "un fichier absent devrait répondre 404"
headers=$(curl -fsSI "$site/")
for h in content-security-policy x-content-type-options x-frame-options strict-transport-security; do
  grep -qi "^$h:" <<<"$headers" || fail "en-tête $h absent"
done
ok "en-têtes de sécurité"

curl -fsS "$site/api/v1/health" | grep -q '"database":"ok"' || fail "l'API ne joint pas la base"
[ "$(curl -s -o /dev/null -w '%{http_code}' "$site/docs")" = 200 ] # adresse inconnue : ouvre l'application
ok "API et base"

email="${ADMIN_EMAIL:-admin@sahaza-group.com}"
login=$(mktemp); trap 'rm -f "$login" "$login.jar"' EXIT
printf '{"email":"%s","password":"%s"}' "$email" "$(secret secrets/admin_password)" > "$login"
token=$(curl -fsS -H 'Content-Type: application/json' -d @"$login" "$site/api/v1/auth/login" | sed -n 's/.*"access_token":"\([^"]*\)".*/\1/p')
[ -n "$token" ] || fail "connexion administrateur refusée"
curl -fsS -H "Authorization: Bearer $token" "$site/api/v1/auth/me" | grep -q '"is_superadmin":true' || fail "le compte n'est pas administrateur"
curl -fsS -H "Authorization: Bearer $token" "$site/api/v1/admin/tenants" | grep -q '"total":1' || fail "liste des organisations"
grep -q "$(secret secrets/admin_password)" <(secret secrets/ACCES_ADMIN.txt) || fail "ACCES_ADMIN.txt ne donne pas le mot de passe"
ok "compte administrateur"

docker compose exec -T worker python -m scripts.with_secrets python -c "
from app.connectors.prestashop import PrestaShopConnector
from app.connectors.base import ConnectorError
import asyncio
async def main():
    for host in ('db:5432', 'pgadmin:8080', 'api:8000', '127.0.0.1:8000'):
        c = PrestaShopConnector('http://' + host, 'x', timeout=5)
        try:
            await c.get_order_state('1')
        except ConnectorError as e:
            assert 'interne' in repr(e.__cause__ or e.__context__), repr(e)
        else:
            raise SystemExit('réseau interne joignable : ' + host)
asyncio.run(main())
" || fail "le réseau interne est joignable depuis une adresse de boutique"
[ "$(docker compose exec -T api id -u | tr -d '\r')" != 0 ] || fail "l'API tourne en root"
docker compose exec -T api python -c "import pathlib; p=pathlib.Path('/data/storage/essai'); p.write_text('x'); p.unlink()" || fail "stockage non accessible"
ok "protections des conteneurs"

for _ in $(seq 1 60); do curl -fsS -o /dev/null "$pgadmin/misc/ping" 2>/dev/null && break; sleep 2; done
curl -fsS -o /dev/null "$pgadmin/misc/ping" || fail "pgAdmin ne répond pas"
docker compose exec -T pgadmin sh -c 'test -s /var/lib/pgadmin/storage/*/.pgpass' || fail "pgAdmin n'a pas reçu l'accès à la base"
docker compose exec -T pgadmin sh -c '/usr/local/pgsql-18/psql "host=db user=sahia dbname=sahia_sav passfile=$(ls /var/lib/pgadmin/storage/*/.pgpass)" -tAc "select count(*) from users"' | grep -q '^1' || fail "pgAdmin ne joint pas la base"
ok "pgAdmin"
echo "Déploiement vérifié."
