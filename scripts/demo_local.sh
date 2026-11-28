#!/bin/sh
# Modo respaldo: los 3 nodos en ESTA computadora (puertos 6001-6003).
# La primera vez crea la carpeta demo_local con llaves, génesis y red.
cd "$(dirname "$0")/.."
PROYECTO="$(pwd)"
if [ ! -f demo_local/config/genesis.json ]; then
  .venv/bin/python -m agua preparar-demo --dir demo_local || exit 1
fi
if [ "$(uname)" = "Darwin" ]; then
  for NOMBRE in joseph vazquez pinto; do
    osascript -e "tell application \"Terminal\" to do script \"cd '$PROYECTO' && sh scripts/arrancar_nodo.sh $NOMBRE --dir demo_local\"" >/dev/null
  done
  osascript -e "tell application \"Terminal\" to do script \"cd '$PROYECTO' && sleep 8 && sh scripts/arrancar_panel.sh vazquez --dir demo_local\"" >/dev/null
  echo "Se abrieron 4 ventanas de Terminal (3 nodos y el panel)."
else
  echo "Abre 4 terminales en $PROYECTO y ejecuta una orden en cada una:"
  for NOMBRE in joseph vazquez pinto; do echo "  sh scripts/arrancar_nodo.sh $NOMBRE --dir demo_local"; done
  echo "  sh scripts/arrancar_panel.sh vazquez --dir demo_local"
fi
echo "Explorador de cada nodo: http://127.0.0.1:7001  7002  7003"
echo "Panel de control:        http://127.0.0.1:8002"
