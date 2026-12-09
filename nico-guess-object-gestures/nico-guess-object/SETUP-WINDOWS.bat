@echo off
setlocal
set "NICO_MODEL_SOURCE=%~f1"
pushd "%~dp0" || exit /b 1

if not exist ".venv\Scripts\python.exe" (
    if exist "%LOCALAPPDATA%\Programs\Python\Python311\python.exe" (
        "%LOCALAPPDATA%\Programs\Python\Python311\python.exe" -m venv .venv
    ) else (
        py -3.11 -m venv .venv
    )
    if errorlevel 1 goto :failed
)

".venv\Scripts\python.exe" -c "import sys; sys.exit(sys.version_info[:2] != (3, 11) or sys.maxsize <= 2**32)"
if errorlevel 1 (
    echo Use 64-bit Python 3.11 to create the project's .venv.
    goto :failed
)

if defined NICO_MODEL_SOURCE (
    ".venv\Scripts\python.exe" tools\prepare_portable.py --from "%NICO_MODEL_SOURCE%"
) else (
    ".venv\Scripts\python.exe" tools\prepare_portable.py
)
if errorlevel 1 goto :failed

".venv\Scripts\python.exe" -m pip install -r requirements-windows.lock.txt
if errorlevel 1 goto :failed
".venv\Scripts\python.exe" -m pip install --no-deps -e .
if errorlevel 1 goto :failed
".venv\Scripts\python.exe" -m pip check
if errorlevel 1 goto :failed

echo Setup complete. Open START-NICO-GAME.bat or START-ROBOT-NICO.vbs.
popd
pause
exit /b 0

:failed
echo Setup stopped. Read the message above and see docs\perenos-i-zvuk.md.
popd
pause
exit /b 1
