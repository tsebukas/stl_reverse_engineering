# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

**MeshToBody CLI** is a command-line tool that converts mesh files (STL, OBJ, etc.) to refined solid bodies using FreeCAD in headless mode. The tool is based on the original FreeCAD MeshToBody macro by NSUBB (DesignWeaver3D), adapted for automated batch processing.

**Original Repository**: https://github.com/NSUBB/MeshToBody
**Forum Thread**: https://forum.freecad.org/viewtopic.php?t=101189

## Development Commands

### Running MeshToBody CLI

```batch
# Windows - Use wrapper (auto-detects FreeCAD)
meshtobody.bat input.stl
meshtobody.bat *.stl

# Linux/Mac - Use wrapper (auto-detects FreeCAD)
./meshtobody.sh input.stl
./meshtobody.sh *.stl

# Direct Python execution for debugging
"C:\Program Files\FreeCAD 1.0\bin\python.exe" meshtobody_cli.py input.stl
```

### Running Add Sleeves Tool

```bash
# Interactive sleeve installation with visual hole markers
python add_sleeves.py model.step

# Custom hole detection parameters
python add_sleeves.py model.step --min-diameter 3.0 --max-diameter 5.0

# Custom sleeve parameters (target inner diameter and wall thickness)
python add_sleeves.py model.step --sleeve-target-diameter 3.6 --sleeve-thickness 0.25

# Batch sleeve installation (non-interactive)
python add_sleeves.py model.step --no-visual --auto-all

# Example with real filename (use quotes for paths with spaces)
python add_sleeves.py "HMG7.3 Creality OEM-CR10S-Ender3-5 2-Screw Mount V2.step" --sleeve-thickness 0.25
```

**Workflow:** Detects both analytical + tessellated holes -> visual selection -> replaces selected tessellated holes with analytical cylinders -> installs sleeves with 1:1 matching

### Testing

Manual testing workflow:
```batch
# Test MeshToBody conversion
meshtobody.bat test.stl

# Test batch processing
meshtobody.bat *.stl

# Test different formats
meshtobody.bat test.stl -f fcstd
meshtobody.bat test.stl -f iges

# Test large meshes (if available)
meshtobody.bat large_mesh.stl --no-skip-large

# Test sleeve installation
python add_sleeves.py "model.step" --sleeve-thickness 0.25
```

## Architecture

### File Structure

- `meshtobody_cli.py` - Main Python script (runs with FreeCAD Python)
- `meshtobody.bat` - Windows wrapper (auto-detects FreeCAD installation)
- `meshtobody.sh` - Linux/Mac wrapper (auto-detects FreeCAD installation)
- `add_sleeves.py` - Visual sleeve installation tool with hole detection
- `README.md` - User documentation
- `CLAUDE.md` - This file

### Entry Points

1. **main()** - CLI entry point (meshtobody_cli.py:448)
   - Parses arguments using argparse
   - Validates input files exist and are readable
   - Determines output format and filenames
   - Calls process_files()
   - Returns appropriate exit codes (0=success, 1=failure)

2. **process_files()** - Batch processor
   - Processes each input file independently in separate FreeCAD documents
   - Sorts files by complexity (component count, then facet count)
   - Generates output filename for each input (auto-naming)
   - Tracks success/failure statistics
   - Calls process_single_file() for each

3. **process_single_file()** - Single file handler
   - Creates new FreeCAD document per file
   - Loads mesh using load_mesh_file()
   - Converts to solid via convert_single_mesh()
   - Exports to specified format via export_document()
   - Handles cleanup on both success and failure paths

### Conversion Pipeline

The conversion follows a multi-stage pipeline for each mesh:

1. **Evaluation** (`evaluate_mesh`) - Determines strategy based on mesh properties:
   - Multi-component meshes -> fusion path
   - Clean solid meshes -> direct conversion
   - Self-intersecting meshes -> component splitting
   - Invalid solid meshes -> repair attempt

2. **Component Splitting** (`split_components_safe`) - Separates multi-component meshes into individual components using `Mesh.getSeparateComponents()`

3. **Mesh Repair** (`attempt_mesh_repair`) - Conservative repair for solid meshes:
   - Harmonizes normals
   - Removes duplicate points/facets
   - Fills holes up to 100 units
   - Only repairs solid meshes (skips overlapping meshes to avoid destructive changes)

4. **Solid Conversion** (`convert_mesh_to_solid`) - Core conversion process:
   - Mesh -> Shape (using `makeShapeFromMesh`)
   - Shape -> Solid (using `Part.Solid`)
   - Solid -> Refined Solid (using `Part::Refine`)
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
- `input.stl` -> `input.step` (default STEP format)
- `input.stl -f stl` -> `input_solid.stl` (avoids overwriting input)
- `input.stl -f fcstd` -> `input.FCStd` (FreeCAD native format)
- `input.stl -f iges` -> `input.iges` (legacy CAD format)
- Special characters in filenames are sanitized for compatibility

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
- `process_files()` - Batch file processor with complexity-based sorting
- `process_single_file()` - Single file handler with error recovery
- `export_document()` - Multi-format export (STEP, FCStd, STL, IGES)
- `load_mesh_file()` - Mesh loading with format auto-detection

### Core Conversion (from original macro)
- `convert_single_mesh()` - Single mesh conversion with strategy selection
- `evaluate_mesh()` - Determines conversion strategy based on mesh topology
- `convert_mesh_to_solid()` - Core conversion logic with pragmatic fallback
- `split_components_safe()` - Separates multi-component meshes
- `attempt_mesh_repair()` - Conservative mesh repair for solid meshes
- `fusion_solids()` - Combines multiple solids into one
- `cleanup_interims()` - Removes temporary objects from document

### Sleeve Installation (`add_sleeves.py`)
- `main()` - CLI entry point with argparse
- `detect_tessellated_holes()` - Detects cylindrical holes in tessellated geometry
- `find_analytical_cylinders()` - Finds analytical cylindrical faces
- `group_coaxial_faces()` - Groups cylinder faces belonging to same hole
- `replace_tessellated_with_analytical()` - Replaces tessellated holes with analytical cylinders
- `create_sleeve_for_hole()` - Creates individual sleeve (hollow cylinder) geometry
- `display_holes_with_model()` - Visual display with ocp_vscode

## Dependencies

### MeshToBody CLI (`meshtobody_cli.py`)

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

### Add Sleeves (`add_sleeves.py`)

Required Python packages:
- `build123d` - CAD modeling library for sleeve creation and boolean operations
- `numpy` - Numerical computing for vector calculations
- `ocp_vscode` - Visual display (optional, falls back to text mode)
- `OCP.BRepAdaptor`, `OCP.GeomAbs` - OpenCASCADE surface analysis

Standard Python modules:
- `argparse` - CLI argument parsing
- `pathlib.Path` - Path manipulation
- `sys`, `math` - System utilities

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

## Version Information

- **Current Version**: 2.2.0 (2025-12-04)
- **Python Shebang**: `#!/usr/bin/env python3`
- **License**: GPL-3.0-or-later
- **Original Author**: NSUBB (DesignWeaver3D)

## Development Environment

- **Required FreeCAD Version**: 0.20 or later
- **Platform**: Cross-platform (Windows, Linux, Mac)

**Two Python Environments Required:**

| Tool | Python Environment | Key Packages |
|------|-------------------|--------------|
| `meshtobody_cli.py` | FreeCAD's Python (`bin\python.exe`) | FreeCAD, Mesh, Part, PartDesign |
| `add_sleeves.py` | System Python 3.x | build123d, numpy, ocp_vscode |

This is a critical architectural distinction - mesh-to-solid conversion requires FreeCAD's embedded Python, while sleeve installation uses standard Python with the build123d CAD library.

No automated test suite. Use manual testing workflow documented above.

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

- **Critical**: Must use FreeCAD's Python interpreter for meshtobody_cli.py (not system Python)
- All paths are resolved to absolute before passing to FreeCAD
- Each file is processed in separate FreeCAD document (memory isolation)
- Output filenames are auto-generated from input names (no overwrites)
- STEP export uses `Import.export(bodies, path)` (exports bodies, not raw shapes)
- Original mesh objects are deleted after successful conversion (memory cleanup)
- Exit codes: 0 = success, 1 = failure (all files failed or invalid arguments)
- Processing order: files sorted by complexity (component count, then facet count)
