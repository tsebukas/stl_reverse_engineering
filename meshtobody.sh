#!/bin/bash
# MeshToBody CLI wrapper for Linux/Mac
# Automatically finds FreeCAD installation and runs the script

# Get the directory where this script is located
SCRIPT_DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )" && pwd )"

# Try to find FreeCAD Python
FREECAD_PYTHON=""

# Linux - try common locations
if command -v freecad-python3 &> /dev/null; then
    FREECAD_PYTHON="freecad-python3"
elif [ -f "/usr/bin/freecad-python3" ]; then
    FREECAD_PYTHON="/usr/bin/freecad-python3"
elif [ -f "/usr/local/bin/freecad-python3" ]; then
    FREECAD_PYTHON="/usr/local/bin/freecad-python3"
# Mac - try common locations
elif [ -f "/Applications/FreeCAD.app/Contents/Resources/bin/python" ]; then
    FREECAD_PYTHON="/Applications/FreeCAD.app/Contents/Resources/bin/python"
fi

# Check if FREECAD_PYTHON environment variable is set
if [ -n "$FREECAD_PYTHON_ENV" ]; then
    FREECAD_PYTHON="$FREECAD_PYTHON_ENV"
fi

if [ -z "$FREECAD_PYTHON" ]; then
    echo "ERROR: FreeCAD Python not found!"
    echo "Please install FreeCAD or set FREECAD_PYTHON_ENV environment variable."
    echo ""
    echo "Example: export FREECAD_PYTHON_ENV=/path/to/freecad/python"
    exit 1
fi

# Run the Python script with FreeCAD's Python
"$FREECAD_PYTHON" "$SCRIPT_DIR/meshtobody_cli.py" "$@"
