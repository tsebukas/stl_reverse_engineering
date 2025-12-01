#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Replace Holes - Analytical Cylinder Replacement Tool
====================================================
Replaces tessellated holes in STEP files with analytical cylindrical surfaces.
Works together with detect_holes.py for precise hole detection and replacement.

Usage:
    python replace_holes.py model.step --holes-json holes.json
    python replace_holes.py model.step --holes-json holes.json --target-diameter 4.2
    python replace_holes.py model.step --holes-json holes.json --z-top 5.55 --z-bottom -0.1
"""

import sys
import json
import argparse
import numpy as np
from pathlib import Path
from typing import List, Dict, Tuple, Optional

try:
    from build123d import *
    from OCP.BRep import BRep_Builder
    from OCP.TopoDS import TopoDS_Compound
    from OCP.BRepAdaptor import BRepAdaptor_Surface
    from OCP.GeomAbs import GeomAbs_Cylinder
except ImportError as e:
    print("ERROR: Required modules not found!")
    print("Make sure you have build123d installed:")
    print("pip install build123d numpy")
    sys.exit(1)


def load_holes_from_json(json_path: str) -> List[Dict]:
    """Load holes from detect_holes.py JSON output."""
    try:
        with open(json_path, 'r') as f:
            data = json.load(f)
        
        if 'holes' not in data:
            raise ValueError("Invalid JSON format: missing 'holes' key")
        
        holes = []
        for hole in data['holes']:
            # Ensure we have all required fields
            if 'center' not in hole or 'diameter' not in hole:
                print(f"Warning: Skipping hole with missing data: {hole}")
                continue
                
            center = hole['center']
            if len(center) != 3:
                print(f"Warning: Invalid center coordinates: {center}")
                continue
                
            # Get axis vector (default to Z-axis if missing)
            axis = hole.get('axis', [0, 0, 1])
            if len(axis) != 3:
                print(f"Warning: Invalid axis vector: {axis}, using default Z-axis")
                axis = [0, 0, 1]
                
            holes.append({
                'x': float(center[0]),
                'y': float(center[1]), 
                'z': float(center[2]),
                'axis': [float(axis[0]), float(axis[1]), float(axis[2])],
                'diameter': float(hole['diameter']),
                'radius': float(hole.get('radius', hole['diameter'] / 2)),
                'source_file': hole.get('source_file', 'unknown')
            })
        
        return holes
        
    except FileNotFoundError:
        print(f"Error: Holes JSON file not found: {json_path}")
        sys.exit(1)
    except json.JSONDecodeError as e:
        print(f"Error: Invalid JSON format in {json_path}: {e}")
        sys.exit(1)
    except Exception as e:
        print(f"Error loading holes from {json_path}: {e}")
        sys.exit(1)


def create_cylinder_at_position(x: float, y: float, z: float, axis: List[float], radius: float, length: float) -> Solid:
    """Create a cylinder at specified position with given axis direction and length."""
    try:
        # Normalize axis vector
        axis_vec = np.array(axis)
        axis_vec = axis_vec / np.linalg.norm(axis_vec)
        
        # Create cylinder along Z axis first
        with BuildPart() as cyl:
            with BuildSketch(Plane.XY):
                Circle(radius)
            extrude(amount=length)
        
        # Calculate rotation to align with axis direction
        # Standard cylinder is along Z axis [0, 0, 1]
        z_axis = np.array([0, 0, 1])
        
        # If axis is already aligned with Z, no rotation needed
        if np.allclose(axis_vec, z_axis) or np.allclose(axis_vec, -z_axis):
            # Just move to position, optionally flip if axis is negative Z
            if np.dot(axis_vec, z_axis) < 0:
                # Flip cylinder if axis points in negative Z direction
                cylinder = cyl.part.rotate(Axis.X, 180)
            else:
                cylinder = cyl.part
        else:
            # Calculate rotation axis and angle
            rotation_axis = np.cross(z_axis, axis_vec)
            
            # Handle case where vectors are parallel (shouldn't happen given above check)
            if np.allclose(rotation_axis, [0, 0, 0]):
                cylinder = cyl.part
            else:
                rotation_axis = rotation_axis / np.linalg.norm(rotation_axis)
                
                # Calculate rotation angle
                cos_angle = np.dot(z_axis, axis_vec)
                angle = np.arccos(np.clip(cos_angle, -1, 1)) * 180 / np.pi
                
                # Create rotation axis object
                rot_axis = Axis(origin=(0, 0, 0), direction=tuple(rotation_axis))
                
                # Apply rotation
                cylinder = cyl.part.rotate(rot_axis, angle)
        
        # Move to final position
        # Calculate center position - we want the hole center to be at (x, y, z)
        # Move cylinder so its center aligns with the hole center
        center_offset = length / 2
        final_pos = (
            x - axis_vec[0] * center_offset,
            y - axis_vec[1] * center_offset,
            z - axis_vec[2] * center_offset
        )
        
        cylinder = cylinder.move(Location(final_pos))
        return cylinder
        
    except Exception as e:
        print(f"Error creating cylinder at ({x:.4f}, {y:.4f}, {z:.4f}): {e}")
        import traceback
        traceback.print_exc()
        return None


def create_compound_from_cylinders(cylinders: List[Solid]) -> Solid:
    """Create a compound object from multiple cylinders for boolean operation."""
    try:
        if not cylinders:
            raise ValueError("No cylinders provided")
        
        if len(cylinders) == 1:
            return cylinders[0]
        
        # Create compound using OpenCASCADE
        builder = BRep_Builder()
        compound = TopoDS_Compound()
        builder.MakeCompound(compound)
        
        for cyl in cylinders:
            if cyl is not None:
                builder.Add(compound, cyl.wrapped)
        
        return Solid(compound)
        
    except Exception as e:
        print(f"Error creating compound: {e}")
        return None


def verify_cylinders(model: Solid, expected_count: int, expected_diameter: float, tolerance: float = 0.1) -> bool:
    """Verify that the expected number of analytical cylinders exist in the model."""
    try:
        cylinders = []
        
        for face in model.faces():
            adaptor = BRepAdaptor_Surface(face.wrapped)
            if adaptor.GetType() == GeomAbs_Cylinder:
                cyl = adaptor.Cylinder()
                diameter = cyl.Radius() * 2
                
                if abs(diameter - expected_diameter) < tolerance:
                    cylinders.append({
                        'diameter': diameter,
                        'x': cyl.Location().X(),
                        'y': cyl.Location().Y(),
                        'z': cyl.Location().Z()
                    })
        
        if len(cylinders) != expected_count:
            print(f"WARNING: Expected {expected_count} cylinders, found {len(cylinders)}")
            for i, cyl in enumerate(cylinders, 1):
                print(f"  #{i}: D{cyl['diameter']:.3f} @ ({cyl['x']:.3f}, {cyl['y']:.3f}, {cyl['z']:.3f})")
            return False
        
        print(f"Found {len(cylinders)} analytical cylindrical surfaces")
        return True
        
    except Exception as e:
        print(f"Error verifying cylinders: {e}")
        return False


def calculate_model_volume(model: Solid) -> float:
    """Calculate the volume of a model for comparison."""
    try:
        return model.volume
    except:
        return 0.0


def main():
    """Main entry point."""
    parser = argparse.ArgumentParser(
        description='Replace tessellated holes with analytical cylinders',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  %(prog)s model.step --holes-json holes.json
  %(prog)s model.step --holes-json holes.json --target-diameter 4.2 --output model_fixed.step
  %(prog)s model.step --holes-json holes.json --z-top 5.55 --z-bottom -0.1
        """)
    
    parser.add_argument('step_file', help='Input STEP file')
    parser.add_argument('--holes-json', required=True,
                        help='Holes JSON file from detect_holes.py')
    parser.add_argument('--target-diameter', type=float,
                        help='Target diameter in mm (default: use from JSON)')
    parser.add_argument('--z-top', type=float,
                        help='Cylinder top Z coordinate (default: hole Z + 0.05)')
    parser.add_argument('--z-bottom', type=float,
                        help='Cylinder bottom Z coordinate (default: auto from holes)')
    parser.add_argument('--output', '-o', type=str,
                        help='Output STEP file (default: input_fixed.step)')
    
    args = parser.parse_args()
    
    # Validate input file
    step_path = Path(args.step_file)
    if not step_path.exists():
        print(f"Error: STEP file not found: {step_path}")
        sys.exit(1)
    
    # Determine output filename
    if args.output:
        output_path = Path(args.output)
    else:
        output_path = step_path.with_stem(step_path.stem + "_fixed")
    
    print(f"Loading: {step_path}")
    print(f"Loading holes from: {args.holes_json}")
    print()
    
    # Load model and holes
    try:
        model = import_step(str(step_path))
        original_volume = calculate_model_volume(model)
        print(f"Original model volume: {original_volume:.2f} mm³")
    except Exception as e:
        print(f"Error loading STEP file: {e}")
        sys.exit(1)
    
    holes = load_holes_from_json(args.holes_json)
    
    if not holes:
        print("No holes found in JSON file")
        sys.exit(1)
    
    print(f"Found {len(holes)} holes to replace:")
    for i, hole in enumerate(holes, 1):
        print(f"  #{i}: X={hole['x']:.4f}, Y={hole['y']:.4f}, D{hole['diameter']:.3f} mm")
    print()
    
    # Determine parameters
    if args.target_diameter:
        target_diameter = args.target_diameter
        target_radius = target_diameter / 2
    else:
        # Use average diameter from holes
        target_diameter = np.mean([h['diameter'] for h in holes])
        target_radius = target_diameter / 2
        print(f"Using average diameter from holes: {target_diameter:.3f} mm")
    
    # Calculate cylinder length
    if args.z_top or args.z_bottom:
        # Manual Z range specified
        if args.z_top:
            z_top = args.z_top
        else:
            max_z = max([h['z'] for h in holes])
            z_top = max_z + 0.05
        
        if args.z_bottom:
            z_bottom = args.z_bottom
        else:
            min_z = min([h['z'] for h in holes])
            z_bottom = min_z - 0.05
            
        cylinder_length = z_top - z_bottom
        print("Parameters:")
        print(f"  Target diameter: {target_diameter:.3f} mm")
        print(f"  Manual Z range: {z_bottom:.2f} to {z_top:.2f} mm")
        print(f"  Cylinder length: {cylinder_length:.2f} mm")
    else:
        # Auto-calculate length based on model thickness
        # Use a generous length that should penetrate through most parts
        cylinder_length = 20.0  # Default 20mm length
        print("Parameters:")
        print(f"  Target diameter: {target_diameter:.3f} mm")
        print(f"  Auto cylinder length: {cylinder_length:.2f} mm")
    
    print()
    
    # Create cylinders
    print("Creating cylinders...")
    cylinders = []
    for i, hole in enumerate(holes, 1):
        axis_str = f"[{hole['axis'][0]:.3f}, {hole['axis'][1]:.3f}, {hole['axis'][2]:.3f}]"
        print(f"  Cylinder #{i} @ X={hole['x']:.4f}, Y={hole['y']:.4f}, Z={hole['z']:.4f}, axis={axis_str}")
        
        cylinder = create_cylinder_at_position(
            hole['x'], hole['y'], hole['z'], hole['axis'], target_radius, cylinder_length
        )
        
        if cylinder is not None:
            cylinders.append(cylinder)
        else:
            print(f"  WARNING: Failed to create cylinder #{i}")
    
    if not cylinders:
        print("Error: No cylinders created")
        sys.exit(1)
    
    print(f"Successfully created {len(cylinders)} cylinders")
    print()
    
    # Perform boolean operation
    print("Performing boolean cut...")
    try:
        # Create compound of all cylinders
        combined_tool = create_compound_from_cylinders(cylinders)
        
        if combined_tool is None:
            print("Error: Failed to create compound tool")
            sys.exit(1)
        
        # Single boolean operation
        result = model - combined_tool
        
        result_volume = calculate_model_volume(result)
        print(f"  Original volume: {original_volume:.2f} mm³")
        print(f"  Result volume: {result_volume:.2f} mm³")
        
        volume_diff = original_volume - result_volume
        expected_volume = len(holes) * np.pi * (target_radius**2) * cylinder_length
        print(f"  Volume removed: {volume_diff:.2f} mm³ (expected: {expected_volume:.2f} mm³)")
        
    except Exception as e:
        print(f"Error during boolean operation: {e}")
        sys.exit(1)
    
    print()
    
    # Verify result
    print("Verifying result...")
    success = verify_cylinders(result, len(holes), target_diameter)
    print()
    
    # Export result
    try:
        export_step(result, str(output_path))
        print(f"Saved: {output_path}")
        
        if success:
            print("SUCCESS: Hole replacement completed successfully")
            return 0
        else:
            print("WARNING: Hole replacement completed with warnings")
            return 1
            
    except Exception as e:
        print(f"Error saving result: {e}")
        return 1


if __name__ == "__main__":
    sys.exit(main())