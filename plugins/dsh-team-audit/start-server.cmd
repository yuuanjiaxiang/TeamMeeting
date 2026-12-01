@echo off
cd /d "%~dp0"
if not defined DSH_AUDIT_TOKEN (
  echo Set DSH_AUDIT_TOKEN in this terminal before launching.
  pause
  exit /b 1
)
node server\server.mjs
pause
