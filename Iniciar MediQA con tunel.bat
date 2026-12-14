@echo off
REM Doble clic: levanta la base (Docker), MediQA y el tunel https de Cloudflare.
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -NoExit -File "%~dp0iniciar-tunel.ps1"
