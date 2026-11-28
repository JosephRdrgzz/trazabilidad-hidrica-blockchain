#!/bin/sh
# Arranca un nodo. Uso:  sh scripts/arrancar_nodo.sh joseph [--dir demo_local]
cd "$(dirname "$0")/.."
if [ -z "$1" ]; then echo "Uso: sh scripts/arrancar_nodo.sh NOMBRE [--dir CARPETA]"; exit 1; fi
NOMBRE="$1"; shift
exec .venv/bin/python -m agua nodo --nombre "$NOMBRE" "$@"
