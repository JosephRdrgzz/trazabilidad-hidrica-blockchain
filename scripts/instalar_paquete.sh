#!/bin/sh
# Instala el paquete que te mandaron. Uso:  sh scripts/instalar_paquete.sh paquete-NOMBRE.zip
cd "$(dirname "$0")/.."
if [ -z "$1" ]; then echo "Uso: sh scripts/instalar_paquete.sh paquete-NOMBRE.zip"; exit 1; fi
exec .venv/bin/python -m agua instalar-paquete "$@"
