@echo off
rem Panel web con botones (sensores, Autoridad, Auditor segun las llaves locales).
rem Uso:  scripts\arrancar_panel.bat vazquez [--dir demo_local]
cd /d "%~dp0.."
if "%1"=="" (echo Uso: scripts\arrancar_panel.bat NODO [opciones] & exit /b 1)
.venv\Scripts\python -m agua panel --nodo %*
