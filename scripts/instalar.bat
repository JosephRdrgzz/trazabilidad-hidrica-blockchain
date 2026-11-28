@echo off
rem Instala el proyecto en Windows. Uso:  scripts\instalar.bat
cd /d "%~dp0.."
py -3 -m venv .venv || python -m venv .venv
if errorlevel 1 exit /b 1
.venv\Scripts\python -m pip install --upgrade pip
.venv\Scripts\python -m pip install -r requirements.txt
if errorlevel 1 exit /b 1
echo Listo. Prueba con:  scripts\pruebas.bat
