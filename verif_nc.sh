#!/usr/bin/env sh
# Lance la vérification Netflix NC. Options : voir README, ex. ./verif_nc.sh --tout --limit 300
cd "$(dirname "$0")" && exec python3 verif_nc.py "$@"
