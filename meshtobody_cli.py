#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
MeshToBody CLI - Command-line interface for mesh to solid conversion
---------------------------------------------------------------------
Version: 2.1.0
Date:    2025-11-28
Author:  NSUBB (DesignWeaver3D)
License: GPL-3.0-or-later

Description:
    Command-line tool to convert mesh files (STL, OBJ, etc.) to FreeCAD solid bodies.
    Runs FreeCAD in headless mode without GUI.

Usage:
    python meshtobody_cli.py input.stl -o output.FCStd
    python meshtobody_cli.py *.stl -o output.FCStd
    python meshtobody_cli.py input.stl -o output.step --format step
"""

import sys
import os
import argparse
import time
from pathlib import Path

# Import FreeCAD modules
try:
    import FreeCAD
    import Mesh
    import Part
    import PartDesign
except ImportError as e:
    print("ERROR: FreeCAD Python modules not found!")
    print("Make sure you're running this with FreeCAD's Python interpreter.")
    print("\nOn Windows: C:\\Program Files\\FreeCAD\\bin\\python.exe meshtobody_cli.py")
    print("On Linux: freecad-python3 meshtobody_cli.py")
    print("On Mac: /Applications/FreeCAD.app/Contents/Resources/bin/python meshtobody_cli.py")
    sys.exit(1)

# --- Core conversion functions (from original macro) ---

def cleanup_interims(doc, names, label=None, verbose=False):
    """Remove interim objects by name if they still exist in the document."""
    for name in names:
        obj = doc.getObject(name)
        if obj:
            try:
                doc.removeObject(name)
                if verbose and label:
                    print(f"🧹 Cleaned up {label}: {name}")
            except Exception as e:
                if verbose:
                    print(f"⚠️ Could not remove {name}: {e}")
    doc.recompute()

def attempt_mesh_repair(mesh_obj):
    """Conservative repair for mesh objects."""
    try:
        mesh = mesh_obj.Mesh
        if not mesh.isSolid():
            print("🔧 Skipping repair: mesh is not solid (repairs can be destructive on overlap).")
            return False
        print(f"🔧 Conservative repair for '{mesh_obj.Name}'...")
        mutable_mesh = Mesh.Mesh(mesh.Topology)
        if hasattr(mutable_mesh, "harmonizeNormals"):
            mutable_mesh.harmonizeNormals()
        for method in ["removeDuplicatedPoints", "removeDuplicatedFacets", "removeInvalidPoints"]:
            if hasattr(mutable_mesh, method):
                getattr(mutable_mesh, method)()
        if hasattr(mutable_mesh, "fillupHoles"):
            mutable_mesh.fillupHoles(100)
        mesh_obj.Mesh = mutable_mesh
        FreeCAD.ActiveDocument.recompute()
        return mutable_mesh.isSolid() and not mutable_mesh.hasNonManifolds() and not mutable_mesh.hasSelfIntersections()
    except Exception as e:
        print(f"Repair failed: {e}")
        return False

def convert_mesh_to_solid(mesh_obj, base_name, doc):
    """Convert mesh to solid with refinement."""
    try:
        # Mesh → Shape
        shape_obj = doc.addObject('Part::Feature', base_name + "_shape")
        shape = Part.Shape()
        shape.makeShapeFromMesh(mesh_obj.Mesh.Topology, 0.1, False)
        shape_obj.Shape = shape

        if not shape_obj.Shape.Faces:
            raise ValueError("No faces to build solid")

        # Shape → Solid
        solid_obj = doc.addObject("Part::Feature", base_name + "_solid")
        solid_obj.Shape = Part.Solid(Part.Shell(shape_obj.Shape.Faces))

        # Solid → Refine
        refined_obj = doc.addObject("Part::Refine", base_name + "_solid_refined")
        refined_obj.Source = solid_obj
        solid_obj.Visibility = False
        doc.recompute()

        # Pragmatic validity check
        target_shape = None
        if refined_obj.Shape and refined_obj.Shape.Solids:
            target_shape = refined_obj.Shape
        elif solid_obj.Shape and solid_obj.Shape.Solids:
            print(f"⚠️ Refine invalid for {base_name}, keeping unrefined solid")
            target_shape = solid_obj.Shape
        else:
            raise ValueError("No usable solid produced")

        # Final keeper: simple copy
        simple_copy_obj = doc.addObject("Part::Feature", base_name + "_solid_simple")
        simple_copy_obj.Shape = target_shape

        # Delete interims
        for o in (shape_obj, solid_obj, refined_obj):
            if doc.getObject(o.Name):
                doc.removeObject(o.Name)
        doc.recompute()

        return True, simple_copy_obj, []

    except Exception as e:
        for name in [base_name + "_shape", base_name + "_solid", base_name + "_solid_refined"]:
            if doc.getObject(name):
                doc.removeObject(name)
        print(f"❌ Solid conversion failed for '{mesh_obj.Name}': {e}")
        return False, None, []

def fusion_solids(solids, base_name, doc):
    """Fuse multiple solids into one."""
    if len(solids) == 0:
        return False, None, []
    if len(solids) == 1:
        return True, solids[0], []

    print(f"🔄 Creating fusion for {len(solids)} solids...")
    fusion = doc.addObject("Part::MultiFuse", base_name + "_fusion")
    fusion.Shapes = solids
    for s in solids:
        s.Visibility = False
    doc.recompute()

    return True, fusion, []

def split_components_safe(mesh_obj, base_name, doc):
    """Split mesh into separate components."""
    try:
        print(f"🔄 Splitting components for '{mesh_obj.Name}'...")
        comps = mesh_obj.Mesh.getSeparateComponents()
        comp_objs = []
        for i, comp in enumerate(comps):
            comp_name = f"{base_name}_comp_{i+1:02d}"
            comp_obj = doc.addObject("Mesh::Feature", comp_name)
            comp_obj.Mesh = comp
            comp_objs.append(comp_obj)
        doc.recompute()
        print(f"✅ Split produced {len(comp_objs)} components")
        return comp_objs, (len(comp_objs) > 1)
    except Exception as e:
        print(f"SplitComponents failed for '{mesh_obj.Name}': {e}")
        return [], False

def evaluate_mesh(mesh_obj):
    """Determine conversion strategy based on mesh properties."""
    mesh = mesh_obj.Mesh
    comps = mesh.countComponents()
    if comps > 1:
        return "fusion"
    if mesh.isSolid() and not mesh.hasNonManifolds() and not mesh.hasSelfIntersections():
        return "proceed"
    if not mesh.isSolid() and mesh.hasSelfIntersections():
        return "try_split"
    if mesh.isSolid():
        return "try_repair"
    return "repair"

def convert_single_mesh(mesh_obj, doc):
    """Convert a single mesh to body."""
    base_name = mesh_obj.Name
    decision = evaluate_mesh(mesh_obj)

    interims = []
    try:
        if decision == "proceed":
            success, final_solid, _ = convert_mesh_to_solid(mesh_obj, base_name, doc)

        elif decision == "fusion":
            comp_objs, _ = split_components_safe(mesh_obj, base_name, doc)
            interims.extend([c.Name for c in comp_objs])

            solids = []
            for i, comp_obj in enumerate(comp_objs):
                comp_name = comp_obj.Name
                success_i, solid_i, _ = convert_mesh_to_solid(comp_obj, f"{base_name}_comp_{i+1:02d}", doc)
                if doc.getObject(comp_name):
                    doc.removeObject(comp_name)
                if success_i and solid_i:
                    solids.append(solid_i)
                else:
                    raise RuntimeError(f"Component {comp_name} failed conversion")

            success, final_solid, _ = fusion_solids(solids, base_name, doc)

        elif decision == "try_split":
            comp_objs, is_true_comp = split_components_safe(mesh_obj, base_name, doc)
            interims.extend([c.Name for c in comp_objs])

            if is_true_comp:
                solids = []
                for i, comp_obj in enumerate(comp_objs):
                    comp_name = comp_obj.Name
                    success_i, solid_i, _ = convert_mesh_to_solid(comp_obj, f"{base_name}_comp_{i+1:02d}", doc)
                    if doc.getObject(comp_name):
                        doc.removeObject(comp_name)
                    if success_i and solid_i:
                        solids.append(solid_i)
                    else:
                        raise RuntimeError(f"Component {comp_name} failed conversion")
                success, final_solid, _ = fusion_solids(solids, base_name, doc)
            else:
                print("🧩 Split produced only one component, treating as single mesh.")
                success, final_solid, _ = convert_mesh_to_solid(mesh_obj, base_name, doc)

        elif decision == "try_repair":
            print(f"🔧 Attempting repair for '{mesh_obj.Name}'...")
            if attempt_mesh_repair(mesh_obj):
                success, final_solid, _ = convert_mesh_to_solid(mesh_obj, base_name, doc)
            else:
                print(f"⏭️ Skipping '{mesh_obj.Name}' (repair not successful)")
                return False, None

        else:
            print(f"⏭️ Skipping '{mesh_obj.Name}' (not solid and no split path)")
            return False, None

        if success and final_solid:
            mesh_name = mesh_obj.Name

            body = doc.addObject("PartDesign::Body", base_name + "_Body")
            body.BaseFeature = final_solid
            final_solid.Visibility = False

            if doc.getObject(mesh_obj.Name):
                doc.removeObject(mesh_obj.Name)

            cleanup_interims(doc, interims, label="mesh component")

            doc.recompute()
            print(f"✅ Created Body: {body.Name}")
            return True, (mesh_name, body.Name)

        raise RuntimeError("Conversion failed")

    except Exception as e:
        print(f"❌ Conversion failed for '{mesh_obj.Name}': {e}")
        cleanup_interims(doc, interims, label="failure cleanup")
        for suffix in ["_Body", "_fusion"]:
            name = f"{base_name}{suffix}"
            if doc.getObject(name):
                doc.removeObject(name)
        doc.recompute()
        return False, None

# --- CLI-specific functions ---

def load_mesh_file(doc, filepath):
    """Load a mesh file into the document."""
    filepath = Path(filepath)
    if not filepath.exists():
        print(f"❌ File not found: {filepath}")
        return None

    print(f"📂 Loading: {filepath.name}")
    try:
        mesh_obj = doc.addObject("Mesh::Feature", filepath.stem)
        mesh_obj.Mesh = Mesh.Mesh(str(filepath))
        doc.recompute()

        facets = mesh_obj.Mesh.CountFacets
        comps = mesh_obj.Mesh.countComponents()
        print(f"📐 Mesh has {facets} facets, {comps} components")

        return mesh_obj
    except Exception as e:
        print(f"❌ Failed to load {filepath}: {e}")
        return None

def export_document(doc, output_path, export_format):
    """Export document to specified format."""
    output_path = Path(output_path).resolve()

    # Get all bodies in document
    bodies = [obj for obj in doc.Objects if obj.TypeId == "PartDesign::Body"]

    if not bodies:
        print("⚠️ No bodies found to export")
        return False

    print(f"📦 Exporting {len(bodies)} body(ies) to {output_path}")
    print(f"📍 Absolute path: {output_path.absolute()}")

    try:
        if export_format.lower() in ['fcstd', 'freecad']:
            # Save as FreeCAD document
            doc.saveAs(str(output_path))
            print(f"✅ Saved to: {output_path}")

        elif export_format.lower() in ['step', 'stp']:
            # Export as STEP
            if bodies:
                import Import
                Import.export(bodies, str(output_path))
                print(f"✅ Exported to STEP: {output_path}")
                if output_path.exists():
                    print(f"✓ File verified to exist at: {output_path}")
                else:
                    print(f"⚠️ Warning: File not found after export!")
            else:
                print("⚠️ No valid shapes to export")
                return False

        elif export_format.lower() in ['stl']:
            # Export as STL
            shapes = [body.Shape for body in bodies if hasattr(body, 'Shape')]
            if shapes:
                import MeshPart
                mesh = MeshPart.meshFromShape(Part.makeCompound(shapes), LinearDeflection=0.1)
                mesh.write(str(output_path))
                print(f"✅ Exported to STL: {output_path}")
            else:
                print("⚠️ No valid shapes to export")
                return False

        elif export_format.lower() in ['iges', 'igs']:
            # Export as IGES
            if bodies:
                import Import
                Import.export(bodies, str(output_path))
                print(f"✅ Exported to IGES: {output_path}")
                if output_path.exists():
                    print(f"✓ File verified to exist at: {output_path}")
                else:
                    print(f"⚠️ Warning: File not found after export!")
            else:
                print("⚠️ No valid shapes to export")
                return False

        else:
            print(f"❌ Unsupported export format: {export_format}")
            return False

        return True

    except Exception as e:
        print(f"❌ Export failed: {e}")
        return False

def process_single_file(input_file, output_path, export_format, skip_large):
    """Process a single mesh file."""
    # Create new document for this file
    doc = FreeCAD.newDocument("MeshToBody_CLI")
    FreeCAD.setActiveDocument(doc.Name)

    # Load mesh file
    mesh_obj = load_mesh_file(doc, input_file)
    if not mesh_obj:
        return False

    facets = mesh_obj.Mesh.CountFacets
    comps = mesh_obj.Mesh.countComponents()

    # Skip guardrail
    if skip_large and comps > 50:
        print(f"⚠️ Skipping {mesh_obj.Name} ({comps} components > 50)")
        return False

    if facets > 10000:
        print(f"⏳ {mesh_obj.Name} exceeds 10k facets. Expect long processing time...")
    print(f"▶️ Starting conversion for {mesh_obj.Name}, please wait...")

    start = time.perf_counter()
    try:
        success, names = convert_single_mesh(mesh_obj, doc)
        elapsed = time.perf_counter() - start
        if success:
            mesh_name, body_name = names
            print(f"✅ {mesh_name} converted to {body_name} in {elapsed:.2f}s")

            # Export immediately
            if export_document(doc, output_path, export_format):
                print(f"✅ Exported to: {output_path}")
                return True
            else:
                print(f"⚠️ Conversion succeeded but export failed")
                return False
        else:
            print(f"⏭️ {mesh_obj.Name} skipped after {elapsed:.2f}s")
            return False
    except Exception as e:
        print(f"❌ Error converting {mesh_obj.Name}: {e}")
        return False

def process_files(input_files, output_path, export_format, skip_large):
    """Process multiple mesh files - each gets its own output file."""
    print("\n🚀 MeshToBody CLI started...\n")

    total_start = time.perf_counter()
    results = {"converted": 0, "skipped": 0, "failed": 0}

    # Process each file separately
    for idx, input_file in enumerate(input_files, 1):
        input_path = Path(input_file)

        # Generate output filename for this input file
        if export_format == 'stl':
            output_name = input_path.stem + "_solid." + export_format
        else:
            output_name = input_path.stem + "." + export_format

        file_output_path = input_path.parent / output_name

        print(f"\n=== [{idx}/{len(input_files)}] {input_path.name} ===")
        print(f"📝 Output: {file_output_path.name}")

        success = process_single_file(str(input_path), str(file_output_path), export_format, skip_large)

        if success:
            results["converted"] += 1
        else:
            results["failed"] += 1

    total_elapsed = time.perf_counter() - total_start

    # Summary
    print(f"\n=== Conversion complete: {results['converted']} converted, "
          f"{results['skipped']} skipped, {results['failed']} failed ===")
    print(f"⏱️ Total elapsed time: {total_elapsed:.2f}s")

    if results["converted"] > 0:
        print(f"\n✅ All done! {results['converted']} file(s) converted successfully")
        return 0
    else:
        print("\n⚠️ No meshes were successfully converted")
        return 1

def main():
    """Main entry point for CLI."""
    parser = argparse.ArgumentParser(
        description='Convert mesh files to FreeCAD solid bodies (headless mode)',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  %(prog)s input.stl                        # Auto-generates input.step
  %(prog)s input.stl -o output.FCStd
  %(prog)s mesh1.stl mesh2.stl -o result.FCStd
  %(prog)s *.stl -o output.step --format step
  %(prog)s input.stl -f stl                 # Auto-generates input_solid.stl
        """
    )

    parser.add_argument('input_files', nargs='+',
                        help='Input mesh file(s) (STL, OBJ, etc.)')
    parser.add_argument('-o', '--output', required=False,
                        help='Output file path (default: auto-generate from input)')
    parser.add_argument('-f', '--format', default='step',
                        choices=['fcstd', 'step', 'stp', 'stl', 'iges', 'igs'],
                        help='Output format (default: step)')
    parser.add_argument('--no-skip-large', action='store_true',
                        help='Process meshes with >50 components (may be very slow)')
    parser.add_argument('--version', action='version', version='MeshToBody CLI 2.1.0')

    args = parser.parse_args()

    # Expand wildcards and collect files
    input_files = []
    for pattern in args.input_files:
        from glob import glob
        matches = glob(pattern)
        if matches:
            input_files.extend(matches)
        else:
            input_files.append(pattern)  # Keep as-is if no matches

    # Validate input files and convert to absolute paths
    valid_files = []
    for f in input_files:
        abs_path = Path(f).resolve()
        if abs_path.exists():
            valid_files.append(str(abs_path))
        else:
            print(f"⚠️ File not found: {f}")

    if not valid_files:
        print("❌ No valid input files specified!")
        return 1

    # Determine output format
    export_format = args.format

    # If output path is specified with extension, auto-detect format
    if args.output:
        output_ext = Path(args.output).suffix.lower().lstrip('.')
        if output_ext and output_ext in ['fcstd', 'step', 'stp', 'stl', 'iges', 'igs']:
            export_format = output_ext
        # Note: output path is ignored for batch processing, only format matters
        if len(valid_files) > 1:
            print(f"📝 Note: Processing {len(valid_files)} files - each will get its own output file")

    # Process files (output_path is not used anymore, generated per-file)
    return process_files(valid_files, None, export_format, not args.no_skip_large)

if __name__ == "__main__":
    sys.exit(main())
