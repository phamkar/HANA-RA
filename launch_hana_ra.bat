@echo off
rem HANA-RA (HANA Restraint Analyzer) - launcher for Windows 10/11.
rem
rem   launch_hana_ra.bat                      choose a HANA folder in the window
rem   launch_hana_ra.bat --dir C:\HANA\2GJH   open a HANA job directly
rem
rem Python used, first that applies: %HANA_RA_PYTHON%, %HANA_STUDIO_PYTHON%,
rem the active virtual environment, the active conda environment, the "py"
rem launcher, then python on PATH.  main.py then checks requirements.txt and
rem installs what is missing where that is safe (see README.md).
setlocal
set "HERE=%~dp0"
set "PY=%HANA_RA_PYTHON%"
set "PYARGS="
if "%PY%"=="" set "PY=%HANA_STUDIO_PYTHON%"
if not "%PY%"=="" goto run
if defined VIRTUAL_ENV if exist "%VIRTUAL_ENV%\Scripts\python.exe" set "PY=%VIRTUAL_ENV%\Scripts\python.exe"
if not "%PY%"=="" goto run
if defined CONDA_PREFIX if exist "%CONDA_PREFIX%\python.exe" set "PY=%CONDA_PREFIX%\python.exe"
if not "%PY%"=="" goto run
where py >nul 2>nul
if not errorlevel 1 (
    set "PY=py"
    set "PYARGS=-3"
    goto run
)
where python >nul 2>nul
if not errorlevel 1 (
    set "PY=python"
    goto run
)
echo HANA-RA needs Python 3.9 or later, and none was found on this computer.
echo Install it from https://www.python.org/downloads/ and start HANA-RA again.
pause
exit /b 1

:run
"%PY%" %PYARGS% "%HERE%main.py" %*
set "STATUS=%ERRORLEVEL%"
if "%STATUS%"=="0" goto end
echo.
echo HANA-RA stopped with exit code %STATUS% - the messages above say why.
if not defined HRS_NO_PAUSE pause
:end
exit /b %STATUS%
