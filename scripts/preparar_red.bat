@echo off
rem Arma la red de 3 computadoras y deja un paquete (.zip) por persona.
rem Uso:  scripts\preparar_red.bat joseph=IP vazquez=IP pinto=IP   (sin argumentos, pregunta las IP)
cd /d "%~dp0.."
.venv\Scripts\python -m agua preparar-red %*
