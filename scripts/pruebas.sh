#!/bin/sh
# Corre todas las pruebas automáticas (tardan unos 25 segundos).
cd "$(dirname "$0")/.."
exec .venv/bin/python -m unittest discover -s pruebas -t . -v
