#!/bin/sh
# Panel web con botones (sensores, Autoridad, Auditor según las llaves locales).
# Uso:  sh scripts/arrancar_panel.sh vazquez [--dir demo_local]
cd "$(dirname "$0")/.."
if [ -z "$1" ]; then echo "Uso: sh scripts/arrancar_panel.sh NODO [opciones]"; exit 1; fi
NODO="$1"; shift
exec .venv/bin/python -m agua panel --nodo "$NODO" "$@"
