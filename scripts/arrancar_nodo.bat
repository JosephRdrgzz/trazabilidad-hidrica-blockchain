@echo off
rem Arranca un nodo. Uso:  scripts\arrancar_nodo.bat vazquez [--dir demo_local]
cd /d "%~dp0.."
if "%1"=="" (echo Uso: scripts\arrancar_nodo.bat NOMBRE [--dir CARPETA] & exit /b 1)
.venv\Scripts\python -m agua nodo --nombre %*
