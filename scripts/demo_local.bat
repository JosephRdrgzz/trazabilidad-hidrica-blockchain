@echo off
rem Modo respaldo: los 3 nodos en ESTA computadora (puertos 6001-6003).
cd /d "%~dp0.."
if not exist demo_local\config\genesis.json (
  .venv\Scripts\python -m agua preparar-demo --dir demo_local
  if errorlevel 1 exit /b 1
)
for %%N in (joseph vazquez pinto) do start "nodo %%N" cmd /k .venv\Scripts\python -m agua nodo --nombre %%N --dir demo_local
timeout /t 8 >nul
start "panel" cmd /k .venv\Scripts\python -m agua panel --nodo vazquez --dir demo_local
echo Se abrieron 4 ventanas (3 nodos y el panel).
echo Explorador de cada nodo: http://127.0.0.1:7001  7002  7003
echo Panel de control:        http://127.0.0.1:8002
