@echo off
rem Corre todas las pruebas automaticas (unos 25 segundos).
cd /d "%~dp0.."
.venv\Scripts\python -m unittest discover -s pruebas -t . -v
