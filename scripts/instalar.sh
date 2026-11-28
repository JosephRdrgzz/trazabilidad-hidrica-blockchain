#!/bin/sh
# Instala el proyecto en macOS o Linux. Uso:  sh scripts/instalar.sh
set -e
cd "$(dirname "$0")/.."
python3 -m venv .venv
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install -r requirements.txt
echo "Listo. Prueba con:  sh scripts/pruebas.sh"
