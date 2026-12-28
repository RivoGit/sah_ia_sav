#!/usr/bin/env bash
# Contrôle GitHub : lance une commande et, si elle échoue, affiche la fin de sa sortie en tête du rapport.
set -uo pipefail
"$@" 2>&1 | tee /tmp/sortie.txt
code=${PIPESTATUS[0]}
tail -c 1500 /tmp/sortie.txt > /tmp/rapport.txt
if [ "$code" != 0 ]; then
  if [ "$1" = docker ] || [ "$1" = bash ]; then
    docker compose ps -a --format '{{.Service}} {{.Status}}' >> /tmp/rapport.txt 2>&1
    docker compose logs --no-color --tail 8 migrate api worker pgadmin db 2>&1 | tail -c 1900 >> /tmp/rapport.txt
  fi
  detail=$(sed 's/\x1b\[[0-9;]*[A-Za-z]//g; s/%/%25/g; s/\r//g' /tmp/rapport.txt | awk '{printf "%s%%0A", $0}')
  echo "::error title=$1 a échoué::$detail"
fi
exit "$code"
