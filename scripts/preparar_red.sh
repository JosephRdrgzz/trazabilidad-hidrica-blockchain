#!/bin/sh
# Arma la red de 3 computadoras y deja un paquete (.zip) por persona.
# Uso:  sh scripts/preparar_red.sh joseph=IP vazquez=IP pinto=IP
#       (sin argumentos, pregunta las IP)
cd "$(dirname "$0")/.."
exec .venv/bin/python -m agua preparar-red "$@"
