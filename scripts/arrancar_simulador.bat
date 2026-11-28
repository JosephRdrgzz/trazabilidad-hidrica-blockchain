@echo off
rem Arranca el simulador contra el nodo local. Uso:
rem   scripts\arrancar_simulador.bat vazquez [--escenario normal] [--dir demo_local]
cd /d "%~dp0.."
if "%1"=="" (echo Uso: scripts\arrancar_simulador.bat NODO [opciones] & exit /b 1)
.venv\Scripts\python -m agua simulador --nodo %*
