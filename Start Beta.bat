@echo off
setlocal
cd /d "%~dp0"
title Mesh Nexus - 0.5.0-beta.1
set PYTHONUTF8=1
set PYTHONDONTWRITEBYTECODE=1
for %%V in (3.12 3.13 3.11) do (
  py -%%V -c "import sys" >nul 2>&1
  if not errorlevel 1 (
    py -%%V start.py
    goto finish
  )
)
python -c "import sys" >nul 2>&1
if errorlevel 1 goto missing
python start.py
goto finish
:missing
echo Install Python 3.12 x64 from python.org with the launcher or PATH enabled.
:finish
pause
