#!/usr/bin/env bash
# Contrôle GitHub : lance une commande et, si elle échoue, affiche la fin de sa sortie en tête du rapport.
set -uo pipefail
"$@" 2>&1 | tee /tmp/sortie.txt
code=${PIPESTATUS[0]}
if [ "$code" != 0 ]; then
  if [ "$1" = docker ] || [ "$1" = bash ]; then
    docker compose ps -a >> /tmp/sortie.txt 2>&1
    docker compose logs --no-color --no-log-prefix --tail 15 migrate api worker web >> /tmp/sortie.txt 2>&1
  fi
  detail=$(tail -c 3500 /tmp/sortie.txt | sed 's/\x1b\[[0-9;]*[A-Za-z]//g; s/%/%25/g; s/\r//g' | awk '{printf "%s%%0A", $0}')
  echo "::error title=$1 a échoué::$detail"
fi
exit "$code"
