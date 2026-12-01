@echo off
title Video Unscrambler
setlocal
set "PYTHONPATH=%~dp0..\..\src;%PYTHONPATH%"
where py >nul 2>nul && (set "PY=py -3") || (set "PY=python")
if "%~1"=="" (
  echo Drag one or more scrambled videos ^(or a folder^) onto this file.
  echo Fixed copies are saved next to the originals as  name_fixed.mp4
  echo.
  pause
  exit /b
)
%PY% -c "import av, numpy" >nul 2>nul || (
  echo One-time setup: installing PyAV so new scramble patterns are found exactly...
  %PY% -m pip install --quiet av numpy
  echo.
)
%PY% -m video_unscrambler %*
echo.
pause
