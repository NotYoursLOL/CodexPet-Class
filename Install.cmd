@echo off
setlocal
pushd "%~dp0" || exit /b 1
python -X utf8 -c "import sys;sys.exit(sys.version_info < (3,10))" >nul 2>&1
if not errorlevel 1 (
  python -X utf8 install.py %*
  goto done
)
py -3 -X utf8 -c "import sys;sys.exit(sys.version_info < (3,10))" >nul 2>&1
if not errorlevel 1 (
  py -3 -X utf8 install.py %*
  goto done
)
echo Please install Python 3.10 or later for Windows and try again.
popd
pause
exit /b 1
:done
set "result=%errorlevel%"
popd
if not "%result%"=="0" pause
exit /b %result%
