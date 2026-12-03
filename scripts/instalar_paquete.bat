@echo off
rem Instala el paquete que te mandaron. Uso:  scripts\instalar_paquete.bat paquete-NOMBRE.zip
cd /d "%~dp0.."
if "%1"=="" (echo Uso: scripts\instalar_paquete.bat paquete-NOMBRE.zip & exit /b 1)
.venv\Scripts\python -m agua instalar-paquete %*
