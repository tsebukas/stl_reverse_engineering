@echo off
REM MeshToBody CLI wrapper for Windows
REM Automatically finds FreeCAD installation and runs the script

setlocal enabledelayedexpansion

REM Search for FreeCAD installations in Program Files
set FREECAD_PYTHON=

REM Search in C:\Program Files\FreeCAD*
for /f "delims=" %%D in ('dir /b /ad "C:\Program Files\FreeCAD*" 2^>nul') do (
    if exist "C:\Program Files\%%D\bin\python.exe" (
        set "FREECAD_PYTHON=C:\Program Files\%%D\bin\python.exe"
        echo Found FreeCAD Python: !FREECAD_PYTHON!
        goto :found
    )
)

REM Search in C:\Program Files (x86)\FreeCAD*
for /f "delims=" %%D in ('dir /b /ad "C:\Program Files (x86)\FreeCAD*" 2^>nul') do (
    if exist "C:\Program Files (x86)\%%D\bin\python.exe" (
        set "FREECAD_PYTHON=C:\Program Files (x86)\%%D\bin\python.exe"
        echo Found FreeCAD Python: !FREECAD_PYTHON!
        goto :found
    )
)

:found
if "%FREECAD_PYTHON%"=="" (
    echo ERROR: FreeCAD Python not found!
    echo Searched in: C:\Program Files\FreeCAD* and C:\Program Files ^(x86^)\FreeCAD*
    echo.
    echo Please install FreeCAD or set FREECAD_PYTHON environment variable.
    echo Example: set FREECAD_PYTHON=C:\Path\To\FreeCAD\bin\python.exe
    exit /b 1
)

REM Get the directory where this batch file is located
set SCRIPT_DIR=%~dp0

REM Run the Python script with FreeCAD's Python
"%FREECAD_PYTHON%" "%SCRIPT_DIR%meshtobody_cli.py" %*
