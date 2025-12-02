#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Interactive Hole Processing - Visual Hole Detection and Replacement
===================================================================
Combined tool for detecting and replacing holes in STEP files with visual selection interface.
Integrates hole detection and analytical cylinder replacement in a single workflow.

Usage:
    python interactive_holes.py model.step
    python interactive_holes.py model.step --min-diameter 3.0 --max-diameter 5.0
    python interactive_holes.py model.step --target-diameter 4.2
"""

import sys
import math
import argparse
import numpy as np
from pathlib import Path
from typing import List, Dict, Tuple, Optional
from collections import defaultdict

try:
    from build123d import *
    from OCP.BRep import BRep_Builder
    from OCP.TopoDS import TopoDS_Compound
    from OCP.BRepAdaptor import BRepAdaptor_Surface, BRepAdaptor_Curve
    from OCP.GeomAbs import GeomAbs_Cylinder
    try:
        from ocp_vscode import show
        VISUAL_AVAILABLE = True
    except ImportError:
        print("Warning: ocp_vscode not available. Visual display will be disabled.")
        VISUAL_AVAILABLE = False
except ImportError as e:
    print("ERROR: Required modules not found!")
    print("Make sure you have build123d and ocp_vscode installed:")
    print("pip install build123d numpy ocp_vscode")
    sys.exit(1)


# === HOLE DETECTION FUNCTIONS (from detect_holes.py) ===

def get_edge_endpoints(edge) -> Tuple[np.ndarray, np.ndarray]:
    """Extract start and end points from an OCC edge."""
    adaptor = BRepAdaptor_Curve(edge)
    p1 = adaptor.Value(adaptor.FirstParameter())
    p2 = adaptor.Value(adaptor.LastParameter())
    return (
        np.array([p1.X(), p1.Y(), p1.Z()]),
        np.array([p2.X(), p2.Y(), p2.Z()])
    )


def fit_circle_to_points(points: List[np.ndarray]) -> Tuple[Optional[np.ndarray], float, np.ndarray, float]:
    """
    Fit a circle to 3D points using least-squares.
    
    Returns:
        center: 3D center point
        radius: Circle radius
        normal: Circle plane normal vector
        error: Fitting error (standard deviation / radius)
    """
    points = np.array(points)
    centroid = points.mean(axis=0)
    centered = points - centroid
    
    # Find best-fit plane using SVD
    _, _, Vt = np.linalg.svd(centered)
    normal = Vt[-1]
    
    # Create local 2D coordinate system on the plane
    if abs(normal[2]) < 0.9:
        u = np.cross(normal, [0, 0, 1])
    else:
        u = np.cross(normal, [1, 0, 0])
    u = u / np.linalg.norm(u)
    v = np.cross(normal, u)
    
    # Project to 2D
    points_2d = np.column_stack([np.dot(centered, u), np.dot(centered, v)])
    
    # Fit circle in 2D using least squares
    A = np.column_stack([2*points_2d[:, 0], 2*points_2d[:, 1], np.ones(len(points_2d))])
    b = points_2d[:, 0]**2 + points_2d[:, 1]**2
    
    try:
        result, _, _, _ = np.linalg.lstsq(A, b, rcond=None)
        cx_2d, cy_2d, c = result
        r = math.sqrt(max(0, c + cx_2d**2 + cy_2d**2))
        
        # Convert back to 3D
        center_3d = centroid + cx_2d * u + cy_2d * v
        
        # Calculate fitting error
        distances = np.linalg.norm(points - center_3d, axis=1)
        error = np.std(distances - r) / r if r > 0.001 else float('inf')
        
        return center_3d, r, normal, error
    except Exception:
        return None, 0.0, np.array([0, 0, 1]), float('inf')


def detect_cylindrical_holes(
    model: Solid,
    min_diameter: float = 0.5,
    max_diameter: float = 100.0,
    max_error: float = 0.02,
    min_segments: int = 6
) -> List[Dict]:
    """
    Detect cylindrical holes in a STEP model.
    
    Returns:
        List of detected holes with properties
    """
    # Extract all edges
    edge_data = [get_edge_endpoints(e.wrapped) for e in model.edges()]
    
    # Build vertex-to-edge adjacency
    def point_key(p, precision=0.001):
        return tuple(np.round(p / precision) * precision)
    
    vertex_to_edges = defaultdict(list)
    for i, (p1, p2) in enumerate(edge_data):
        vertex_to_edges[point_key(p1)].append((i, p1, p2))
        vertex_to_edges[point_key(p2)].append((i, p2, p1))
    
    def find_loop_from_edge(start_idx, used_globally, max_size=100):
        """Find a closed edge loop starting from given edge."""
        p1, p2 = edge_data[start_idx]
        start_key = point_key(p1)
        visited = {start_idx}
        loop_points = [p1]
        current = p2
        
        for _ in range(max_size):
            curr_key = point_key(current)
            if curr_key == start_key and len(loop_points) >= 3:
                return visited, loop_points
            
            found = False
            for edge_idx, ep1, ep2 in vertex_to_edges[curr_key]:
                if edge_idx not in visited and edge_idx not in used_globally:
                    visited.add(edge_idx)
                    loop_points.append(ep1)
                    current = ep2
                    found = True
                    break
            if not found:
                break
        return None, None
    
    # Find all circular loops
    all_circles = []
    used_edges = set()
    
    for start_idx in range(len(edge_data)):
        if start_idx in used_edges:
            continue
        
        edges_in_loop, points = find_loop_from_edge(start_idx, used_edges)
        
        if edges_in_loop and len(points) >= min_segments:
            center, radius, axis, error = fit_circle_to_points(points)
            diameter = radius * 2
            
            if (center is not None and 
                error < max_error and 
                min_diameter <= diameter <= max_diameter):
                
                all_circles.append({
                    'center': center,
                    'diameter': diameter,
                    'radius': radius,
                    'axis': axis,
                    'error': error,
                    'num_segments': len(points)
                })
                used_edges.update(edges_in_loop)
    
    return all_circles


# === HOLE REPLACEMENT FUNCTIONS (from replace_holes.py) ===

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
        z_axis = np.array([0, 0, 1])
        
        # If axis is already aligned with Z, no rotation needed
        if np.allclose(axis_vec, z_axis) or np.allclose(axis_vec, -z_axis):
            if np.dot(axis_vec, z_axis) < 0:
                cylinder = cyl.part.rotate(Axis.X, 180)
            else:
                cylinder = cyl.part
        else:
            # Calculate rotation axis and angle
            rotation_axis = np.cross(z_axis, axis_vec)
            
            if np.allclose(rotation_axis, [0, 0, 0]):
                cylinder = cyl.part
            else:
                rotation_axis = rotation_axis / np.linalg.norm(rotation_axis)
                cos_angle = np.dot(z_axis, axis_vec)
                angle = np.arccos(np.clip(cos_angle, -1, 1)) * 180 / np.pi
                rot_axis = Axis(origin=(0, 0, 0), direction=tuple(rotation_axis))
                cylinder = cyl.part.rotate(rot_axis, angle)
        
        # Move to final position
        center_offset = length / 2
        final_pos = (
            x - axis_vec[0] * center_offset,
            y - axis_vec[1] * center_offset,
            z - axis_vec[2] * center_offset
        )
        
        cylinder = cylinder.move(Location(final_pos))
        return cylinder
        
    except Exception as e:
        print(f"Error creating cylinder: {e}")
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


def create_sleeve_for_hole(hole: Dict, sleeve_target_diameter: float, min_thickness: float = 0.5) -> Optional[Solid]:
    """Create a sleeve insert for a hole to reduce its diameter."""
    try:
        center = hole['center']
        axis = hole.get('axis', [0, 0, 1])  # Default to Z axis
        original_radius = hole['diameter'] / 2
        sleeve_inner_radius = sleeve_target_diameter / 2
        
        # Calculate sleeve outer radius (ensure minimum wall thickness)
        required_outer_radius = sleeve_inner_radius + min_thickness
        sleeve_outer_radius = max(original_radius, required_outer_radius)
        
        # Calculate wall thickness
        wall_thickness = sleeve_outer_radius - sleeve_inner_radius
        
        # Check if sleeve is physically possible (with small tolerance for floating point)
        if wall_thickness < min_thickness - 0.01:
            print(f"  WARNING: Sleeve too thin (wall thickness {wall_thickness:.2f}mm < {min_thickness:.1f}mm) for hole Ø{hole['diameter']:.2f}mm -> Ø{sleeve_target_diameter:.2f}mm")
            return None
        
        # Estimate sleeve length (similar to cylinder length calculation)
        sleeve_length = 10.0  # Default length
        
        # Create sleeve using build123d
        with BuildPart() as sleeve_part:
            # Create outer cylinder
            with BuildSketch(Plane(origin=Vector(*center), z_dir=Vector(*axis))) as sk:
                Circle(sleeve_outer_radius)
            extrude(amount=sleeve_length/2, both=True)
            
            # Subtract inner cylinder
            with BuildSketch(Plane(origin=Vector(*center), z_dir=Vector(*axis))) as sk:
                Circle(sleeve_inner_radius)
            extrude(amount=sleeve_length/2 + 0.1, both=True, mode=Mode.SUBTRACT)
        
        return sleeve_part.part
        
    except Exception as e:
        print(f"Error creating sleeve: {e}")
        return None


def create_sleeves_for_holes(holes: List[Dict], sleeve_target_diameter: float, min_thickness: float = 0.5) -> List[Solid]:
    """Create sleeve inserts for multiple holes."""
    sleeves = []
    
    print(f"Creating sleeves (Ø{sleeve_target_diameter:.1f}mm inner diameter)...")
    
    for i, hole in enumerate(holes, 1):
        original_radius = hole['diameter'] / 2
        sleeve_inner_radius = sleeve_target_diameter / 2
        required_outer_radius = sleeve_inner_radius + min_thickness
        sleeve_outer_radius = max(original_radius, required_outer_radius)
        
        print(f"  Sleeve {i}/{len(holes)} @ ({hole['center'][0]:.2f}, {hole['center'][1]:.2f}, {hole['center'][2]:.2f})")
        print(f"    Original hole O{hole['diameter']:.2f}mm -> sleeve inner O{sleeve_target_diameter:.1f}mm, outer O{sleeve_outer_radius*2:.2f}mm")
        
        sleeve = create_sleeve_for_hole(hole, sleeve_target_diameter, min_thickness)
        
        if sleeve is not None:
            sleeves.append(sleeve)
        else:
            print(f"  WARNING: Failed to create sleeve {i}")
    
    return sleeves


def display_model_with_sleeves(model: Solid, sleeves: List[Solid]) -> bool:
    """Display model with sleeves in different color."""
    try:
        # Import ocp_vscode
        from ocp_vscode import show
        print(f"\nDisplaying model with {len(sleeves)} sleeves...")
        print("Sleeves are shown in red color.")
        print("Using port 3939")
        print("++++")
        
        # Create sleeve names
        sleeve_names = [f"Sleeve {i+1}" for i in range(len(sleeves))]
        
        # Define colors (semi-transparent model, red sleeves)
        model_color = (0.7, 0.7, 0.75, 0.4)  # Semi-transparent gray
        sleeve_colors = [(0.9, 0.3, 0.2, 0.8)] * len(sleeves)  # Red sleeves
        
        # Show with proper names and colors
        show(
            model, *sleeves,
            names=["Model"] + sleeve_names,
            colors=[model_color] + sleeve_colors
        )
        
        return True
        
    except Exception as e:
        print(f"Visual display not available: {e}")
        return False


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
            return False
        
        print(f"SUCCESS: Found {len(cylinders)} analytical cylindrical surfaces")
        return True
        
    except Exception as e:
        print(f"Error verifying cylinders: {e}")
        return False


# === VISUAL INTERFACE FUNCTIONS ===

def create_hole_markers(holes: List[Dict], marker_radius: float = 0.5) -> List[Solid]:
    """Create visual markers for detected holes."""
    markers = []
    
    for i, hole in enumerate(holes):
        try:
            # Create a small sphere at hole center
            center = hole['center']
            marker = Sphere(radius=marker_radius).move(Location((center[0], center[1], center[2])))
            markers.append(marker)
        except Exception as e:
            print(f"Error creating marker for hole {i+1}: {e}")
    
    return markers


def display_holes_with_model(model: Solid, holes: List[Dict]) -> bool:
    """Display model with hole markers if visual display is available."""
    if not VISUAL_AVAILABLE:
        return False
    
    try:
        # Create hole markers
        markers = create_hole_markers(holes, marker_radius=1.0)
        
        # Define colors (use ocp_vscode compatible color names)
        colors = ["red", "green", "blue", "yellow", "orange", "purple", "cyan", "magenta"]
        
        # Create show objects with proper naming and colors
        show_objects = []
        
        # Add main model
        show_objects.append(("Model", model))
        
        # Add each hole marker with specific color and name
        for i, marker in enumerate(markers):
            color = colors[i % len(colors)]
            hole_name = f"Hole {i+1}"
            # Create colored marker object
            show_objects.append((hole_name, marker, color))
        
        print(f"\nDisplaying model with {len(holes)} hole markers...")
        print("Hole markers are colored spheres at hole centers.")
        for i, hole in enumerate(holes):
            color = colors[i % len(colors)]
            center = hole['center']
            print(f"  #{i+1}: {color} marker at ({center[0]:.2f}, {center[1]:.2f}, {center[2]:.2f}) - Ø{hole['diameter']:.2f} mm")
        
        # Use ocp_vscode with names and colors parameters (like universal_holeshrink.py)
        marker_names = [f"Hole {i+1}" for i in range(len(markers))]
        
        # Define distinct colors for each hole (RGBA format)
        marker_colors = []
        for i in range(len(markers)):
            # Use HSV color cycling for distinct colors
            hue = (i * 0.15) % 1.0  # Rotate through colors
            
            # Convert HSV to RGB (simple approximation)
            if hue < 0.166:
                color = (1.0, hue * 6, 0.0, 0.8)  # Red to Yellow
            elif hue < 0.333:
                color = ((0.333 - hue) * 6, 1.0, 0.0, 0.8)  # Yellow to Green
            elif hue < 0.5:
                color = (0.0, 1.0, (hue - 0.333) * 6, 0.8)  # Green to Cyan
            elif hue < 0.666:
                color = (0.0, (0.666 - hue) * 6, 1.0, 0.8)  # Cyan to Blue
            elif hue < 0.833:
                color = ((hue - 0.666) * 6, 0.0, 1.0, 0.8)  # Blue to Magenta
            else:
                color = (1.0, 0.0, (1.0 - hue) * 6, 0.8)  # Magenta to Red
            
            marker_colors.append(color)
        
        # Show with proper names and colors
        show(
            model, *markers,
            names=["Model"] + marker_names,
            colors=[(0.7, 0.7, 0.75, 0.4)] + marker_colors  # Semi-transparent model + colored markers
        )
        
        return True
        
    except Exception as e:
        print(f"Error displaying model: {e}")
        return False


def get_user_action_choice(sleeve_mode: bool = False) -> str:
    """Ask user what action to take with detected holes."""
    if sleeve_mode:
        return 'sleeve'
    
    print("\nChoose action for detected holes:")
    print("  1. Replace holes with analytical cylinders (remove material)")
    print("  2. Install sleeves to reduce hole diameter (add material)")
    print()
    
    try:
        choice = input("Enter choice (1 or 2): ").strip()
        if choice == '1':
            return 'replace'
        elif choice == '2':
            return 'sleeve'
        else:
            print("Invalid choice, defaulting to hole replacement")
            return 'replace'
    except (EOFError, KeyboardInterrupt):
        print("\nNo input available, defaulting to hole replacement")
        return 'replace'


def get_user_hole_selection(holes: List[Dict], auto_select_all: bool = False) -> List[int]:
    """Get user selection of which holes to process."""
    if not holes:
        return []
    
    print(f"\nDetected {len(holes)} holes:")
    print()
    print("  #   Diameter (mm)     X        Y        Z      Segments")
    print("  " + "-" * 55)
    
    for i, hole in enumerate(holes, 1):
        c = hole['center']
        print(f"{i:3d}     {hole['diameter']:7.2f}    {c[0]:7.2f}  {c[1]:7.2f}  {c[2]:7.2f}     {hole['num_segments']:3d}")
    
    print()
    
    # Check if we're running in interactive mode
    try:
        # Test if stdin is available for input
        import sys
        # Windows PowerShell/CMD check - stdin.isatty() is more reliable
        if hasattr(sys.stdin, 'isatty') and sys.stdin.isatty():
            auto_select_all = False  # We're in a real terminal
        else:
            auto_select_all = True
    except:
        auto_select_all = True
    
    if auto_select_all:
        print("Auto-selecting all holes (non-interactive mode)")
        return list(range(len(holes)))
    
    print("Select which holes to replace with analytical cylinders:")
    print("  - Enter hole numbers separated by commas (e.g., 1,2,3)")
    print("  - Enter 'all' to select all holes")
    print("  - Enter 'none' or empty to skip replacement")
    
    while True:
        try:
            selection = input("\nYour selection: ").strip().lower()
            
            if selection == "" or selection == "none":
                return []
            
            if selection == "all":
                return list(range(len(holes)))
            
            # Parse comma-separated numbers
            indices = []
            for part in selection.split(','):
                part = part.strip()
                if part.isdigit():
                    num = int(part)
                    if 1 <= num <= len(holes):
                        indices.append(num - 1)  # Convert to 0-based index
                    else:
                        print(f"Error: Hole number {num} is out of range (1-{len(holes)})")
                        continue
                else:
                    print(f"Error: '{part}' is not a valid hole number")
                    continue
            
            if indices:
                return sorted(list(set(indices)))  # Remove duplicates and sort
            else:
                print("No valid hole numbers entered.")
                
        except (KeyboardInterrupt, EOFError):
            print("\nAuto-selecting all holes (input not available)")
            return list(range(len(holes)))
        except Exception as e:
            print(f"Error parsing selection: {e}")
            # Fallback to all holes
            return list(range(len(holes)))


# === MAIN WORKFLOW ===

def main():
    """Main interactive workflow."""
    parser = argparse.ArgumentParser(
        description='Interactive hole detection and replacement for STEP files',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  %(prog)s model.step                                    # Default M4 holes (4.0-4.5 mm)
  %(prog)s model.step --min-diameter 3.0 --max-diameter 5.0
  %(prog)s model.step --target-diameter 4.2 --cylinder-length 15.0
        """)
    
    parser.add_argument('step_file', help='Input STEP file')
    parser.add_argument('--min-diameter', type=float, default=4.0,
                        help='Minimum hole diameter in mm (default: 4.0)')
    parser.add_argument('--max-diameter', type=float, default=4.5,
                        help='Maximum hole diameter in mm (default: 4.5)')
    parser.add_argument('--max-error', type=float, default=0.02,
                        help='Maximum circle fitting error (default: 0.02)')
    parser.add_argument('--target-diameter', type=float,
                        help='Target replacement diameter in mm (default: average detected)')
    parser.add_argument('--cylinder-length', type=float, default=20.0,
                        help='Cylinder length in mm (default: 20.0)')
    parser.add_argument('--output', '-o', type=str,
                        help='Output STEP file (default: input_fixed.step)')
    parser.add_argument('--no-visual', action='store_true',
                        help='Skip visual display (for non-interactive use)')
    parser.add_argument('--auto-all', action='store_true',
                        help='Automatically select all detected holes')
    parser.add_argument('--sleeve-mode', action='store_true',
                        help='Create sleeves to reduce hole diameter instead of replacing holes')
    parser.add_argument('--sleeve-target-diameter', type=float, default=3.6,
                        help='Target inner diameter for sleeves in mm (default: 3.6)')
    parser.add_argument('--sleeve-thickness', type=float, default=0.5,
                        help='Minimum sleeve wall thickness in mm (default: 0.5)')
    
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
    
    print(f"Loading STEP file: {step_path}")
    
    # Load model
    try:
        model = import_step(str(step_path))
        print(f"Model loaded successfully")
        print(f"Model volume: {model.volume:.2f} mm³")
    except Exception as e:
        print(f"Error loading STEP file: {e}")
        sys.exit(1)
    
    print()
    print(f"Detecting holes (Ø {args.min_diameter:.1f}-{args.max_diameter:.1f} mm)...")
    
    # Detect holes
    try:
        holes = detect_cylindrical_holes(
            model,
            min_diameter=args.min_diameter,
            max_diameter=args.max_diameter,
            max_error=args.max_error
        )
    except Exception as e:
        print(f"Error detecting holes: {e}")
        sys.exit(1)
    
    if not holes:
        print("No holes detected matching the criteria.")
        return 0
    
    # Display visual interface if available and not disabled
    if not args.no_visual:
        visual_displayed = display_holes_with_model(model, holes)
        if not visual_displayed:
            print("Visual display not available. Using text interface only.")
    else:
        print("Visual display disabled by --no-visual flag.")
    
    # Get user action choice (replace holes or create sleeves)
    action = get_user_action_choice(sleeve_mode=args.sleeve_mode)
    
    # Get user selection  
    selected_indices = get_user_hole_selection(holes, auto_select_all=args.auto_all)
    
    if not selected_indices:
        action_word = "sleeve installation" if action == 'sleeve' else "replacement"
        print(f"No holes selected for {action_word}. Exiting.")
        return 0
    
    # Filter selected holes
    selected_holes = [holes[i] for i in selected_indices]
    
    print(f"\nProcessing {len(selected_holes)} selected holes...")
    
    if action == 'sleeve':
        # Sleeve mode
        sleeve_target_diameter = args.sleeve_target_diameter
        sleeve_thickness = args.sleeve_thickness
        
        print(f"Creating sleeves to reduce hole diameter to Ø{sleeve_target_diameter:.1f}mm")
        print(f"Minimum wall thickness: {sleeve_thickness:.1f}mm")
        print()
        
        # Create sleeves for selected holes
        sleeves = create_sleeves_for_holes(selected_holes, sleeve_target_diameter, sleeve_thickness)
        
        if not sleeves:
            print("Error: No sleeves created")
            return 1
        
        print(f"Successfully created {len(sleeves)} sleeves")
        print()
        
        # Combine model with sleeves
        print("Combining model with sleeves...")
        try:
            original_volume = model.volume
            
            # Add sleeves to model
            result = model
            for sleeve in sleeves:
                result = result + sleeve
            
            result_volume = result.volume
            volume_added = result_volume - original_volume
            
            print(f"  Original volume: {original_volume:.2f} mm³")
            print(f"  Result volume: {result_volume:.2f} mm³") 
            print(f"  Volume added: {volume_added:.2f} mm³")
            
        except Exception as e:
            print(f"Error combining model with sleeves: {e}")
            return 1
        
        # Display result with sleeves if visual is enabled
        if not args.no_visual:
            display_model_with_sleeves(model, sleeves)
        
        # Update output filename for sleeve mode
        if not args.output:
            output_path = step_path.with_stem(step_path.stem + "_with_sleeves")
        
    else:
        # Original hole replacement mode
        # Determine target diameter
        if args.target_diameter:
            target_diameter = args.target_diameter
        else:
            target_diameter = np.mean([h['diameter'] for h in selected_holes])
            print(f"Using average diameter: {target_diameter:.3f} mm")
        
        target_radius = target_diameter / 2
        cylinder_length = args.cylinder_length
        
        print(f"Target diameter: {target_diameter:.3f} mm")
        print(f"Cylinder length: {cylinder_length:.2f} mm")
        print()
        
        # Create cylinders for selected holes
        print("Creating cylinders...")
        cylinders = []
        for i, hole in enumerate(selected_holes):
            print(f"  Cylinder {i+1}/{len(selected_holes)} @ ({hole['center'][0]:.2f}, {hole['center'][1]:.2f}, {hole['center'][2]:.2f})")
            
            cylinder = create_cylinder_at_position(
                hole['center'][0], hole['center'][1], hole['center'][2],
                hole['axis'], target_radius, cylinder_length
            )
            
            if cylinder is not None:
                cylinders.append(cylinder)
            else:
                print(f"  WARNING: Failed to create cylinder {i+1}")
        
        if not cylinders:
            print("Error: No cylinders created")
            return 1
        
        print(f"Successfully created {len(cylinders)} cylinders")
        print()
        
        # Perform boolean operation
        print("Performing boolean cut operation...")
        try:
            original_volume = model.volume
            
            # Create compound of all cylinders
            combined_tool = create_compound_from_cylinders(cylinders)
            
            if combined_tool is None:
                print("Error: Failed to create compound tool")
                return 1
            
            # Single boolean operation
            result = model - combined_tool
            
            result_volume = result.volume
            volume_diff = original_volume - result_volume
            expected_volume = len(cylinders) * np.pi * (target_radius**2) * cylinder_length
            
            print(f"  Original volume: {original_volume:.2f} mm³")
            print(f"  Result volume: {result_volume:.2f} mm³")
            print(f"  Volume removed: {volume_diff:.2f} mm³")
            
        except Exception as e:
            print(f"Error during boolean operation: {e}")
            return 1
        
        print()
        
        # Verify result for hole replacement
        print("Verifying result...")
        success = verify_cylinders(result, len(selected_holes), target_diameter)
        print()
    
    # Export result (common for both sleeve and hole replacement)
    try:
        export_step(result, str(output_path))
        print(f"Saved: {output_path}")
        
        if action == 'sleeve':
            print("SUCCESS: Sleeve installation completed successfully")
            return 0
        else:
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