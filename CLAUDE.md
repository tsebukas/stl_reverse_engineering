# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

**MeshToBody CLI** is a command-line tool that converts mesh files (STL, OBJ, etc.) to refined solid bodies using FreeCAD in headless mode. The tool is based on the original FreeCAD MeshToBody macro by NSUBB (DesignWeaver3D), adapted for automated batch processing.

**Original Repository**: https://github.com/NSUBB/MeshToBody
**Forum Thread**: https://forum.freecad.org/viewtopic.php?t=101189

## Running the Tool

### Quick Usage

```batch
# Windows
meshtobody.bat input.stl
meshtobody.bat *.stl

# Linux/Mac
./meshtobody.sh input.stl
./meshtobody.sh *.stl
```

### Direct Python Execution

```batch
# Windows
"C:\Program Files\FreeCAD 1.0\bin\python.exe" meshtobody_cli.py input.stl

# Linux
freecad-python3 meshtobody_cli.py input.stl
```

## Architecture

### File Structure

- `meshtobody_cli.py` - Main Python script (runs with FreeCAD Python)
- `meshtobody.bat` - Windows wrapper (auto-detects FreeCAD installation)
- `meshtobody.sh` - Linux/Mac wrapper (auto-detects FreeCAD installation)
- `README.md` - User documentation
- `CLAUDE.md` - This file

### Entry Points

1. **main()** - CLI entry point (meshtobody_cli.py:448)
   - Parses arguments
   - Validates input files
   - Determines output format
   - Calls process_files()

2. **process_files()** - Batch processor (meshtobody_cli.py:405)
   - Processes each input file independently
   - Generates output filename for each input
   - Creates separate FreeCAD document per file
   - Calls process_single_file() for each

3. **process_single_file()** - Single file handler (meshtobody_cli.py:360)
   - Creates new FreeCAD document
   - Loads mesh
   - Converts to solid
   - Exports to specified format

### Conversion Pipeline

The conversion follows a multi-stage pipeline for each mesh:

1. **Evaluation** (`evaluate_mesh`) - Determines strategy based on mesh properties:
   - Multi-component meshes → fusion path
   - Clean solid meshes → direct conversion
   - Self-intersecting meshes → component splitting
   - Invalid solid meshes → repair attempt

2. **Component Splitting** (`split_components_safe`) - Separates multi-component meshes into individual components using `Mesh.getSeparateComponents()`

3. **Mesh Repair** (`attempt_mesh_repair`) - Conservative repair for solid meshes:
   - Harmonizes normals
   - Removes duplicate points/facets
   - Fills holes up to 100 units
   - Only repairs solid meshes (skips overlapping meshes to avoid destructive changes)

4. **Solid Conversion** (`convert_mesh_to_solid`) - Core conversion process:
   - Mesh → Shape (using `makeShapeFromMesh`)
   - Shape → Solid (using `Part.Solid`)
   - Solid → Refined Solid (using `Part::Refine`)
   - Pragmatic fallback: if refine fails, keeps unrefined solid

5. **Fusion** (`fusion_solids`) - Combines multiple solids using `Part::MultiFuse`

6. **Body Creation** (`convert_single_mesh`) - Final solid becomes BaseFeature of a `PartDesign::Body`

7. **Export** (`export_document`) - Saves to specified format (STEP, FCStd, STL, IGES)

### Batch Processing Strategy

**Per-file processing** (not combined):
- Each input file gets its own FreeCAD document
- Each gets its own output file (auto-generated from input filename)
- Prevents memory accumulation in large batch operations
- Allows parallel processing in the future

**Filename generation**:
- `input.stl` → `input.step` (default)
- `input.stl -f stl` → `input_solid.stl` (avoids overwriting)
- `input.stl -f fcstd` → `input.FCStd`

### Cleanup Strategy

The tool maintains clean state:
- Interim mesh components created during splitting
- Intermediate shape/solid/refined objects during conversion
- Cleanup occurs on both success and failure paths
- Original mesh objects are deleted after successful conversion
- Each file gets fresh FreeCAD document (no cross-contamination)

### Guardrails

- Meshes with >50 components are skipped by default (use `--no-skip-large` to override)
- Warning messages for meshes with >10,000 facets
- Per-file timing and progress reporting
- Absolute path resolution to avoid working directory issues

## Key Functions

### CLI & Batch Processing
- `main()` - Argument parsing and file validation (meshtobody_cli.py:448)
- `process_files()` - Batch file processor (meshtobody_cli.py:405)
- `process_single_file()` - Single file handler (meshtobody_cli.py:360)
- `export_document()` - Multi-format export (meshtobody_cli.py:290)
- `load_mesh_file()` - Mesh loading (meshtobody_cli.py:270)

### Core Conversion (from original macro)
- `convert_single_mesh()` - Single mesh conversion with strategy selection
- `evaluate_mesh()` - Determines conversion strategy based on mesh topology
- `convert_mesh_to_solid()` - Core conversion logic with pragmatic fallback
- `split_components_safe()` - Separates multi-component meshes
- `attempt_mesh_repair()` - Conservative mesh repair for solid meshes
- `fusion_solids()` - Combines multiple solids into one
- `cleanup_interims()` - Removes temporary objects from document

## Dependencies

Required FreeCAD modules (must use FreeCAD's Python):
- `FreeCAD` - Core API
- `Mesh` - Mesh object manipulation
- `Part` - Solid geometry operations
- `PartDesign` - Body creation
- `Import` - STEP/IGES export

Standard Python modules:
- `argparse` - CLI argument parsing
- `pathlib.Path` - Path manipulation
- `time` - Performance timing
- `sys`, `os` - System utilities

## Wrapper Scripts

### Windows (meshtobody.bat)
- Searches `C:\Program Files\FreeCAD*` for any FreeCAD version
- Uses `dir /b /ad` to find directories matching pattern
- Checks for `bin\python.exe` in each
- Falls back to `FREECAD_PYTHON` environment variable

### Linux/Mac (meshtobody.sh)
- Tries `freecad-python3` command first
- Checks common installation paths
- Falls back to `FREECAD_PYTHON_ENV` environment variable

## Testing

No automated test suite. Manual testing workflow:
1. Run with sample STL files
2. Verify output files are created
3. Open output in FreeCAD/CAD software
4. Check geometry quality

Test with:
- Single file
- Multiple files (batch)
- Different formats (step, fcstd, stl, iges)
- Large meshes (>10k facets)
- Multi-component meshes

## Common Development Tasks

### Adding new export format
1. Add format to `choices` in `main()` argument parser
2. Add handler in `export_document()` elif block
3. Import required FreeCAD module
4. Test with sample file

### Modifying conversion logic
All core conversion logic is in the functions inherited from the original macro:
- `evaluate_mesh()` - Change strategy selection
- `convert_mesh_to_solid()` - Modify conversion parameters
- `attempt_mesh_repair()` - Adjust repair operations

### Debugging issues
- Enable verbose output in `cleanup_interims()` (set `verbose=True`)
- Check absolute paths printed by `export_document()`
- Run directly with FreeCAD Python (not wrapper) to see full errors
- Test with single file first, then batch

## Important Notes

- Must use FreeCAD's Python interpreter (not system Python)
- All paths are resolved to absolute before passing to FreeCAD
- Each file is processed in separate FreeCAD document
- Output filenames are auto-generated from input names
- STEP export uses `Import.export(bodies, path)` (not shapes)
- Original mesh objects are deleted after successful conversion
