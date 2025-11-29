"""
Cylindrical Hole Detection for Tessellated STEP Files
======================================================
Detects circular holes in STEP files that have been converted from STL
(where surfaces are B-spline approximations instead of analytical cylinders).

Requirements:
    pip install build123d numpy

Usage:
    from detect_holes import detect_cylindrical_holes
    
    holes = detect_cylindrical_holes("model.step")
    for hole in holes:
        print(f"Diameter: {hole['diameter']:.2f} mm at {hole['center']}")
"""

import math
import sys
import numpy as np
from collections import defaultdict
from typing import List, Dict, Optional, Tuple
from build123d import import_step
from OCP.BRepAdaptor import BRepAdaptor_Curve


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
    step_path: str,
    min_diameter: float = 0.5,
    max_diameter: float = 100.0,
    max_error: float = 0.02,
    min_segments: int = 6
) -> List[Dict]:
    """
    Detect cylindrical holes in a tessellated STEP file.
    
    Args:
        step_path: Path to STEP file
        min_diameter: Minimum hole diameter to detect (mm)
        max_diameter: Maximum hole diameter to detect (mm)
        max_error: Maximum fitting error (relative to radius)
        min_segments: Minimum number of edge segments for a valid circle
        
    Returns:
        List of detected holes with properties:
        - diameter: Hole diameter in mm
        - radius: Hole radius in mm
        - center: (x, y, z) center coordinates
        - axis: (nx, ny, nz) hole axis direction
        - error: Fitting error
    """
    # Load model
    model = import_step(step_path)
    bb = model.bounding_box()
    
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
                    'diameter': diameter,
                    'radius': radius,
                    'center': tuple(center),
                    'axis': tuple(axis),
                    'error': error,
                    'z': center[2],
                    'num_segments': len(points)
                })
                used_edges.update(edges_in_loop)
    
    # Filter circles within bounding box Z range
    z_min, z_max = bb.min.Z, bb.max.Z
    valid_holes = [
        c for c in all_circles 
        if z_min - 1.0 <= c['z'] <= z_max + 1.0
    ]
    
    return valid_holes


def group_holes_by_diameter(holes: List[Dict], tolerance: float = 0.5) -> Dict[float, List[Dict]]:
    """Group detected holes by similar diameter."""
    groups = defaultdict(list)
    for hole in holes:
        d_rounded = round(hole['diameter'] / tolerance) * tolerance
        groups[d_rounded].append(hole)
    return dict(sorted(groups.items()))


def classify_hole(diameter: float) -> str:
    """Classify hole by standard metric sizes."""
    classifications = [
        (1.4, 1.8, "M1.6 clearance"),
        (1.8, 2.4, "M2 clearance"),
        (2.4, 2.8, "M2.5 clearance"),
        (2.9, 3.5, "M3 clearance"),
        (3.5, 4.0, "M3.5 clearance"),
        (4.0, 4.8, "M4 clearance"),
        (4.8, 5.5, "M5 clearance"),
        (5.8, 6.8, "M6 clearance"),
        (7.5, 8.8, "M8 clearance"),
        (9.5, 11.0, "M10 clearance"),
    ]
    
    for min_d, max_d, name in classifications:
        if min_d <= diameter <= max_d:
            return name
    
    return "Custom size"


def print_holes_table(holes: List[Dict], min_diameter: float, max_diameter: float):
    """Print detected holes in a formatted table."""
    if not holes:
        print(f"No holes detected (Ø {min_diameter:.1f}-{max_diameter:.1f} mm)")
        return
    
    print(f"Detected {len(holes)} holes (Ø {min_diameter:.1f}-{max_diameter:.1f} mm):")
    print()
    print("  #   Diameter (mm)      X          Y          Z")
    print("----------------------------------------------------")
    
    for i, hole in enumerate(holes, 1):
        c = hole['center']
        print(f"{i:3d}        {hole['diameter']:.3f}      {c[0]:7.2f}    {c[1]:7.2f}    {c[2]:7.2f}")


def save_holes_json(holes: List[Dict], output_path: str):
    """Save detected holes to JSON file."""
    import json
    
    # Convert numpy arrays to lists for JSON serialization
    json_holes = []
    for hole in holes:
        json_hole = {
            'diameter': hole['diameter'],
            'radius': hole['radius'],
            'center': list(hole['center']),
            'axis': list(hole['axis']),
            'error': hole['error'],
            'num_segments': hole['num_segments'],
            'source_file': hole.get('source_file', 'unknown')
        }
        json_holes.append(json_hole)
    
    with open(output_path, 'w') as f:
        json.dump({
            'holes': json_holes,
            'count': len(json_holes)
        }, f, indent=2)
    
    print(f"Results saved to: {output_path}")


def main():
    """Main CLI entry point."""
    import argparse
    import sys
    import glob
    from pathlib import Path
    
    parser = argparse.ArgumentParser(
        description='Detect cylindrical holes in tessellated STEP files',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  %(prog)s                                                   # Process all *.step files with Ø 4.0-4.5 mm
  %(prog)s model.step --min-diameter 4.0 --max-diameter 4.5
  %(prog)s model.step --min-diameter 3.0 --max-diameter 3.5 --output holes.json
        """)
    
    parser.add_argument('step_file', nargs='?', help='Path to STEP file (optional - processes all *.step files if not specified)')
    parser.add_argument('--min-diameter', type=float, default=4.0,
                        help='Minimum hole diameter in mm (default: 4.0)')
    parser.add_argument('--max-diameter', type=float, default=4.5,
                        help='Maximum hole diameter in mm (default: 4.5)')
    parser.add_argument('--max-error', type=float, default=0.02,
                        help='Maximum fitting error (default: 0.02)')
    parser.add_argument('--output', '-o', type=str,
                        help='Output JSON file path (optional)')
    
    args = parser.parse_args()
    
    # Validate arguments
    if args.min_diameter >= args.max_diameter:
        print("Error: min-diameter must be less than max-diameter")
        sys.exit(1)
    
    # Determine files to process
    if args.step_file:
        # Single file specified
        step_files = [Path(args.step_file)]
        if not step_files[0].exists():
            print(f"Error: File not found: {step_files[0]}")
            sys.exit(1)
    else:
        # Find all *.step files in current directory
        step_patterns = ['*.step', '*.stp', '*.STEP', '*.STP']
        step_files_set = set()
        for pattern in step_patterns:
            step_files_set.update(Path('.').glob(pattern))
        
        step_files = list(step_files_set)
        
        if not step_files:
            print("No STEP files found in current directory")
            sys.exit(1)
        
        # Sort files alphabetically
        step_files.sort()
    
    print(f"Diameter range: {args.min_diameter:.1f} - {args.max_diameter:.1f} mm")
    print(f"Max fitting error: {args.max_error}")
    print()
    
    all_holes = []
    success_count = 0
    
    for step_path in step_files:
        print(f"Analyzing: {step_path}")
        
        try:
            # Detect holes
            holes = detect_cylindrical_holes(
                str(step_path),
                min_diameter=args.min_diameter,
                max_diameter=args.max_diameter,
                max_error=args.max_error
            )
            
            # Filter by diameter range
            filtered_holes = [
                hole for hole in holes
                if args.min_diameter <= hole['diameter'] <= args.max_diameter
            ]
            
            # Add filename to each hole
            for hole in filtered_holes:
                hole['source_file'] = str(step_path.name)
            
            # Sort by Z coordinate, then by Y, then by X
            filtered_holes.sort(key=lambda h: (h['center'][2], h['center'][1], h['center'][0]))
            
            # Print results for this file
            if len(step_files) > 1:
                print(f"  -> Found {len(filtered_holes)} holes")
            else:
                print_holes_table(filtered_holes, args.min_diameter, args.max_diameter)
            
            all_holes.extend(filtered_holes)
            success_count += 1
            
        except Exception as e:
            print(f"  -> Error: {e}")
    
    # Print summary for multiple files
    if len(step_files) > 1:
        print(f"\n=== SUMMARY ===")
        print(f"Processed {success_count}/{len(step_files)} files successfully")
        
        if all_holes:
            # Group by source file for summary
            by_file = {}
            for hole in all_holes:
                filename = hole['source_file']
                if filename not in by_file:
                    by_file[filename] = []
                by_file[filename].append(hole)
            
            print(f"\nDetected {len(all_holes)} holes total (Ø {args.min_diameter:.1f}-{args.max_diameter:.1f} mm):")
            print()
            print("File                                      Holes   Diameter (mm)      X          Y          Z")
            print("-" * 95)
            
            hole_counter = 1
            for filename in sorted(by_file.keys()):
                file_holes = by_file[filename]
                for i, hole in enumerate(file_holes):
                    c = hole['center']
                    if i == 0:
                        file_display = filename[:40]
                    else:
                        file_display = ""
                    print(f"{file_display:<40} {hole_counter:3d}        {hole['diameter']:.3f}      {c[0]:7.2f}    {c[1]:7.2f}    {c[2]:7.2f}")
                    hole_counter += 1
        else:
            print(f"No holes detected (Ø {args.min_diameter:.1f}-{args.max_diameter:.1f} mm)")
    
    # Save to JSON if requested
    if args.output:
        save_holes_json(all_holes, args.output)
    
    return 0 if success_count > 0 else 1


if __name__ == "__main__":
    sys.exit(main())
