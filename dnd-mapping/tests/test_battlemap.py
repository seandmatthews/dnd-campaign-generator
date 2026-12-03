"""Battlemap scene artifacts: XML-safety of labels and the UVTT shape.

Zero dependencies — run directly:  python tests/test_battlemap.py
(also pytest-clean: real asserts, no engine or node involved).

Pins two 2026-09-23 findings: an '&' in a site name used to make scene.svg
unparseable (the rasterizer then died with an opaque sharp error), and the
.uvtt portals/lights did not match the Universal VTT (dd2vtt) shape, so
doors and lights silently failed to import in Foundry. Plus a 2026-10-20
finding from the first live table-setup publish: map_size rode in pixels
(Dungeondraft's dialect) while Atlas VTT — the seam's target — reads it
as squares, so every generated map was refused on import.
"""

import json
import pathlib
import struct
import sys
import tempfile
import xml.etree.ElementTree as ET
import zlib

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent / "src"))
import battlemap  # noqa: E402


FAILED = []


def ok(name, cond, detail=""):
    print(f"  {name}: {'OK' if cond else 'FAIL ' + detail}")
    if not cond:
        FAILED.append(name)
        if "pytest" in sys.modules:
            raise AssertionError(f"{name}: {detail}")


def tiny_png(width, height):
    """A minimal valid grayscale PNG of exactly width x height (stdlib only)
    so wrap() has real bytes whose IHDR matches the scene's pixel size."""
    raw = b"".join(b"\x00" + b"\x96" * width for _ in range(height))

    def chunk(tag, data):
        return (struct.pack(">I", len(data)) + tag + data
                + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF))

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0)
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr)
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def build_site(name):
    """gen + render + wrap into a temp tree; returns (site_dir, uvtt_dict)."""
    with tempfile.TemporaryDirectory() as tmp:
        battlemap.SITES_DIR = pathlib.Path(tmp)
        battlemap.SCENE_DIR = battlemap.SITES_DIR / name
        battlemap.SCENE_FILE = battlemap.SCENE_DIR / "scene.json"
        battlemap.gen_dungeon("20260923", name, 4)
        battlemap.render()
        scene = json.loads(battlemap.SCENE_FILE.read_text(encoding="utf-8"))
        w = int(round(battlemap.u(scene["grids"]["x"] * scene["meters_per_grid"])))
        h = int(round(battlemap.u(scene["grids"]["y"] * scene["meters_per_grid"])))
        battlemap.SCENE_DIR.joinpath("scene.png").write_bytes(tiny_png(w, h))
        battlemap.wrap()
        uvtt_file = next(battlemap.SCENE_DIR.glob("*.uvtt"))
        uvtt = json.loads(uvtt_file.read_text(encoding="utf-8"))
        # hand back the interesting bytes before the temp dir goes away
        return scene, uvtt, battlemap.SCENE_DIR.joinpath("scene.svg").read_text(encoding="utf-8")


def test_ampersand_name_survives_the_pipeline():
    scene, uvtt, _svg = build_site("Marsh & Fen")
    ok("scene.json written", "Marsh & Fen" in scene.get("name", ""))


def test_rendered_svg_parses_and_escapes_labels():
    _scene, _uvtt, svg = build_site("Marsh & Fen")
    try:
        root = ET.fromstring(svg)
    except ET.ParseError as e:
        ok("scene.svg parses with '&' in the name", False, str(e))
        return
    labels = [t.text or "" for t in root.iter("{http://www.w3.org/2000/svg}text")]
    ok("scene.svg parses with '&' in the name", True)
    ok("label text survives unescaped-after-parse",
       any("MARSH & FEN" in t for t in labels), str(labels))


def test_uvtt_portals_and_lights_match_the_spec():
    scene, uvtt, _svg = build_site("Marsh & Fen")
    portals, lights = uvtt["portals"], uvtt["lights"]
    ok("portals exist", len(portals) == len(scene["doors"]) > 0)
    shape_ok = all(
        isinstance(p["bounds"], list) and len(p["bounds"]) == 2
        and {"x", "y"} <= set(p["bounds"][0]) and {"x", "y"} <= set(p["bounds"][1])
        and {"x", "y"} <= set(p["position"])
        and isinstance(p["closed"], bool)
        for p in portals)
    ok("portal bounds are two-point arrays + position", shape_ok)
    symmetric = all(
        abs((p["bounds"][0]["x"] + p["bounds"][1]["x"]) / 2 - p["position"]["x"]) < 0.51
        and abs((p["bounds"][0]["y"] + p["bounds"][1]["y"]) / 2 - p["position"]["y"]) < 0.51
        for p in portals)
    ok("portal segment centers on its position", symmetric)
    n_lights = sum(1 for f in scene["features"] if f["kind"] == "light")
    ok("lights exist", len(lights) == n_lights > 0, f"{len(lights)} vs {n_lights}")
    ok("lights use position + range (not flat x/y/distance)",
       all({"x", "y"} <= set(l["position"]) and isinstance(l["range"], (int, float))
           for l in lights))
    ok("resolution is spec-shaped",
       uvtt["format"] == 0.3 and "map_size" in uvtt["resolution"])


def test_uvtt_map_size_is_cells_not_pixels():
    """Found live 2026-10-20: the file used to carry map_size in PIXELS
    (Dungeondraft's dialect, with pixels_per_grid beside it), but Atlas
    derives one cell as imageWidth / mapSize.x — so the generated map
    read as a 1-pixel-per-cell grid and was refused "too small for its
    grid" by Atlas 0.7.1 itself and by the companion's faithful port.
    The file now speaks Atlas's dialect: map_size in cells, coordinates
    in cells, no contradicting pixels_per_grid."""
    scene, uvtt, _svg = build_site("Marsh & Fen")
    res = uvtt["resolution"]["map_size"]
    px_w = battlemap.u(scene["grids"]["x"] * scene["meters_per_grid"])
    px_h = battlemap.u(scene["grids"]["y"] * scene["meters_per_grid"])
    ok("map_size is in cells (px/grid recovers the image size)",
       abs(res["x"] * battlemap.PIXELS_PER_GRID - px_w) < 0.51
       and abs(res["y"] * battlemap.PIXELS_PER_GRID - px_h) < 0.51,
       f"map_size={res} vs image {px_w}x{px_h}px")
    ok("map_size is squares, not pixels",
       res["x"] < px_w and res["y"] < px_h)
    ok("no pixels_per_grid beside a cells-valued map_size",
       "pixels_per_grid" not in uvtt["resolution"])
    in_bounds = all(
        0 <= p["x"] <= res["x"] + 0.01 and 0 <= p["y"] <= res["y"] + 0.01
        for wall in uvtt["line_of_sight"] for p in wall)
    ok("wall coordinates are in cells within the map", in_bounds)
    in_bounds = all(
        0 <= p["position"]["x"] <= res["x"] + 0.01
        and 0 <= p["position"]["y"] <= res["y"] + 0.01
        and 0 < l["range"] <= max(res["x"], res["y"])
        for p in uvtt["portals"] for l in uvtt["lights"])
    ok("portal and light coordinates are in cells within the map", in_bounds)


def test_walls_hug_the_floor_cells():
    """Found live 2026-10-20 beside the map_size dialect bug: _cell_walls
    grouped horizontal edge runs by the cell's X while the consumer read
    that group key as Y — horizontal walls were laid out transposed,
    past the canvas edge (a 28-row grid grew rings at row 39), and never
    bounding the rooms they were generated from. Every wall ring must
    sit on a boundary of actual floor cells."""
    scene, _uvtt, _svg = build_site("Marsh & Fen")
    mpg = scene["meters_per_grid"]
    T = 0.25
    cells = set()
    for f in scene["features"]:
        if f["kind"] == "prop" and f.get("label") == "floor":
            cells.add((round(f["at"][0] / mpg - 0.5),
                       round(f["at"][1] / mpg - 0.5)))
    ok("floor cells exist", len(cells) > 0)

    def hugs(xs, ys):
        if (max(ys) - min(ys)) <= (max(xs) - min(xs)):
            # a horizontal run: fixed axis is the row boundary
            row = round((min(ys) + T) / mpg)
            col_range = range(int((min(xs) + T) / mpg),
                              int((max(xs) - T) / mpg) + 1)
            return (any((x, row) in cells for x in col_range)
                    or any((x, row - 1) in cells for x in col_range))
        # a vertical run: fixed axis is the column boundary
        col = round((min(xs) + T) / mpg)
        row_range = range(int((min(ys) + T) / mpg),
                          int((max(ys) - T) / mpg) + 1)
        return (any((col, y) in cells for y in row_range)
                or any((col - 1, y) in cells for y in row_range))

    walls = [f for f in scene["features"]
             if f.get("walls") and f["kind"] in ("building", "wall")]
    bad = [f for f in walls
           if not hugs([p[0] for p in f["polygon"]],
                       [p[1] for p in f["polygon"]])]
    ok("every wall ring bounds real floor cells", not bad,
       f"{len(bad)}/{len(walls)} rings off the floor plan")


def test_door_cell_matches_the_wall_the_corridor_pierces():
    """Room B at (10, 5, w=6, h=4): center (13, 7), walls x=10..15, y=5..8.
    Found 2026-09-23: bottom-wall doors carried angle 90 (leaf perpendicular
    to its own wall) and same-center-row pairs put the door on a wall the
    purely-horizontal corridor never crosses."""
    dc = battlemap._door_cell
    # corridor descends into B (acy < bcy): top wall, leaf along the wall
    assert dc(acy=2, acx=13, bx=10, by=5, bw=6, bh=4, bcx=13, bcy=7) == (13, 5, 0)
    # corridor ascends into B (acy > bcy): bottom wall, still horizontal
    assert dc(acy=9, acx=13, bx=10, by=5, bw=6, bh=4, bcx=13, bcy=7) == (13, 8, 0)
    # same center row, B to the right: enters through B's left wall
    assert dc(acy=7, acx=3, bx=10, by=5, bw=6, bh=4, bcx=13, bcy=7) == (10, 7, 90)
    # same center row, B to the left: enters through B's right wall
    assert dc(acy=7, acx=20, bx=10, by=5, bw=6, bh=4, bcx=13, bcy=7) == (15, 7, 90)
    print("  door cells: leaf runs along the pierced wall in all four cases  OK")


def test_dungeon_provenance_carries_rooms():
    """Ticket 60: gen-dungeon's provenance used to omit --rooms — the one
    generator parameter besides the seed — so a provenance-driven regen
    could not reproduce the scene's room count. build_site() requests 4
    rooms; the provenance must say so."""
    scene, _uvtt, _svg = build_site("Marsh & Fen")
    ok("dungeon provenance carries the rooms parameter",
       "rooms=4" in scene["provenance"].get("generator", ""),
       str(scene["provenance"]))


def test_door_cell_vertical_overlap_lands_on_the_breach_cell():
    """Found 2026-10-23 (ticket 59): when A's center row lies INSIDE B's
    row span (rooms moat-separated in columns, overlapping in rows) the
    corridor's horizontal leg pierces B's SIDE wall at A's center row —
    the vertical leg stays inside B and never reaches B's top/bottom
    wall. The door must sit on that breach cell, not on the far
    horizontal wall the old code answered with (a solid wall, at the
    wrong row: no carved gap, no door where the table walks through).
    Room B at (10, 5, w=6, h=4): rows 5..8, columns 10..15, center (13, 7)."""
    dc = battlemap._door_cell
    # A's center row 6 inside B's rows, corridor approaches from the left:
    # breach is B's LEFT wall (x=10) at row 6, leaf vertical
    assert dc(acy=6, acx=3, bx=10, by=5, bw=6, bh=4, bcx=13, bcy=7) == (10, 6, 90)
    # from the right: B's RIGHT wall (x=15) at row 6
    assert dc(acy=6, acx=20, bx=10, by=5, bw=6, bh=4, bcx=13, bcy=7) == (15, 6, 90)
    # B's center row itself, from inside the span: same breach, row 7
    assert dc(acy=7, acx=3, bx=10, by=5, bw=6, bh=4, bcx=13, bcy=8) == (10, 7, 90)
    # and the non-overlap rows still answer with the horizontal walls
    assert dc(acy=2, acx=13, bx=10, by=5, bw=6, bh=4, bcx=13, bcy=7) == (13, 5, 0)
    assert dc(acy=9, acx=13, bx=10, by=5, bw=6, bh=4, bcx=13, bcy=7) == (13, 8, 0)
    print("  door cells: overlap rows breach the SIDE wall at A's center row  OK")


def test_dungeon_doors_lie_on_breached_wall_lines():
    """Ticket 87: dungeon doors must sit ON the breached wall edge (exact cell
    boundary), never half a grid square inside the room."""
    scene, _uvtt, _svg = build_site("Door Alignment")
    mpg = scene["meters_per_grid"]
    ok("dungeon has doors", len(scene["doors"]) > 0)
    for idx, d in enumerate(scene["doors"]):
        x, y = d["at"]
        ang = d["angle"]
        if ang == 0:
            # Horizontal wall: y must be an exact integer multiple of mpg
            rem_y = abs(y / mpg - round(y / mpg))
            ok(f"horizontal door {idx} lies on wall grid line", rem_y < 1e-6,
               f"y={y}, y/mpg={y / mpg}")
        else:
            # Vertical wall: x must be an exact integer multiple of mpg
            rem_x = abs(x / mpg - round(x / mpg))
            ok(f"vertical door {idx} lies on wall grid line", rem_x < 1e-6,
               f"x={x}, x/mpg={x / mpg}")


def test_cave_entrance_breaches_wall_and_sparse_seeds_never_crash():
    """Ticket 87: cave entrance portal must have an open wall breach (no
    continuous solid wall covering the entrance), and gen_cave() must never
    crash even if cellular automata smoothing produces an empty cavity."""
    with tempfile.TemporaryDirectory() as tmp:
        battlemap.SITES_DIR = pathlib.Path(tmp)
        battlemap.SCENE_DIR = battlemap.SITES_DIR / "cave-breach"
        battlemap.SCENE_FILE = battlemap.SCENE_DIR / "scene.json"
        battlemap.gen_cave("20261023", "cave-breach")
        scene = json.loads(battlemap.SCENE_FILE.read_text(encoding="utf-8"))
        mpg = scene["meters_per_grid"]
        door = scene["doors"][0]
        dx, dy = door["at"]
        # Entrance sits on the top wall line (exact multiple of mpg)
        ok("cave entrance sits on wall line",
           abs(dy / mpg - round(dy / mpg)) < 1e-6, f"dy={dy}, dy/mpg={dy / mpg}")
        # No wall polygon may span across (dx, dy)
        blocking = []
        for f in scene["features"]:
            if f.get("walls") and f["kind"] == "wall":
                xs = [p[0] for p in f["polygon"]]
                ys = [p[1] for p in f["polygon"]]
                if min(xs) < dx < max(xs) and min(ys) <= dy <= max(ys):
                    blocking.append(f["polygon"])
        ok("cave entrance has a wall breach (not behind solid wall)",
           not blocking, f"blocked by {len(blocking)} wall ring(s)")

        # Force empty cavity from _cave_cavity -> gen_cave must still succeed
        orig = battlemap._cave_cavity
        battlemap._cave_cavity = lambda s, c, r: []
        try:
            battlemap.SCENE_DIR = battlemap.SITES_DIR / "cave-sparse"
            battlemap.SCENE_FILE = battlemap.SCENE_DIR / "scene.json"
            battlemap.gen_cave("empty-seed", "cave-sparse")
            sparse_scene = json.loads(battlemap.SCENE_FILE.read_text(encoding="utf-8"))
            ok("gen_cave recovers from empty cellular-automata cavity",
               len(sparse_scene["doors"]) == 1)
        finally:
            battlemap._cave_cavity = orig


def test_non_70_pixels_per_grid_and_png_size_validation_and_svg_safety():
    """Ticket 87: render()/wrap() honor scene['pixels_per_grid'], _png_size()
    rejects truncated/non-PNG inputs, empty UVTT slugs default to 'scene',
    and SVG escapes attributes + gives coincident lights unique ids."""
    # _png_size validation
    for label, bad in [("empty", b""), ("truncated", b"\x89PNG\r\n\x1a\n" + b"\x00" * 8),
                       ("non-png", b"NOTAPNG!" + b"\x00" * 32)]:
        try:
            battlemap._png_size(bad)
            ok(f"_png_size rejects {label}", False, "did not raise")
        except ValueError:
            ok(f"_png_size rejects {label}", True)

    with tempfile.TemporaryDirectory() as tmp:
        battlemap.SITES_DIR = pathlib.Path(tmp)
        battlemap.SCENE_DIR = battlemap.SITES_DIR / "hi-res"
        battlemap.SCENE_FILE = battlemap.SCENE_DIR / "scene.json"
        battlemap.gen_dungeon("42", "hi-res", 3)
        scene = json.loads(battlemap.SCENE_FILE.read_text(encoding="utf-8"))
        scene["pixels_per_grid"] = 100
        scene["name"] = "!!!"  # non-ASCII/punctuation -> slug fallback 'scene'
        scene["backdrop"] = '#111" onload="alert(1)'
        # Two coincident lights at exact same position
        scene["features"].append({"kind": "light", "at": [5.0, 5.0], "r": 3.0, "color": "#ffaa00"})
        scene["features"].append({"kind": "light", "at": [5.0, 5.0], "r": 3.0, "color": "#ffaa00"})
        battlemap.SCENE_FILE.write_text(json.dumps(scene), encoding="utf-8")

        battlemap.render()
        svg = battlemap.SCENE_DIR.joinpath("scene.svg").read_text(encoding="utf-8")
        root = ET.fromstring(svg)
        expected_w = scene["grids"]["x"] * 100
        expected_h = scene["grids"]["y"] * 100
        ok("render honors pixels_per_grid=100",
           float(root.attrib["width"]) == expected_w
           and float(root.attrib["height"]) == expected_h,
           f"{root.attrib.get('width')}x{root.attrib.get('height')} vs {expected_w}x{expected_h}")
        grad_ids = [el.attrib["id"] for el in root.iter("{http://www.w3.org/2000/svg}radialGradient")]
        ok("coincident lights get unique SVG gradient ids",
           len(grad_ids) == len(set(grad_ids)) and len(grad_ids) >= 2, str(grad_ids))

        battlemap.SCENE_DIR.joinpath("scene.png").write_bytes(tiny_png(expected_w, expected_h))
        battlemap.wrap()
        uvtt_path = battlemap.SCENE_DIR / "scene.uvtt"
        ok("empty slug falls back to scene.uvtt", uvtt_path.exists())
        uvtt = json.loads(uvtt_path.read_text(encoding="utf-8"))
        ok("wrap converts 100px/grid back to exact cell map_size",
           uvtt["resolution"]["map_size"] == {"x": scene["grids"]["x"], "y": scene["grids"]["y"]},
           str(uvtt["resolution"]))


def test_gen_camp_ground_matches_grid_dimensions():
    """Ticket 87: gen_camp ground rect must match exact grid meters."""
    with tempfile.TemporaryDirectory() as tmp:
        battlemap.SITES_DIR = pathlib.Path(tmp)
        battlemap.gen_camp("99", "camp-align")
        scene = json.loads((pathlib.Path(tmp) / "camp-align" / "scene.json").read_text(encoding="utf-8"))
        ground = next(f for f in scene["features"] if f["kind"] == "ground")
        xs = [p[0] for p in ground["polygon"]]
        ys = [p[1] for p in ground["polygon"]]
        exp_w = round(scene["grids"]["x"] * scene["meters_per_grid"], 3)
        exp_h = round(scene["grids"]["y"] * scene["meters_per_grid"], 3)
        ok("gen_camp ground matches grid width/height",
           abs(max(xs) - exp_w) < 1e-3 and abs(max(ys) - exp_h) < 1e-3,
           f"{max(xs)}x{max(ys)} vs {exp_w}x{exp_h}")


if __name__ == "__main__":
    test_ampersand_name_survives_the_pipeline()
    test_rendered_svg_parses_and_escapes_labels()
    test_uvtt_portals_and_lights_match_the_spec()
    test_uvtt_map_size_is_cells_not_pixels()
    test_walls_hug_the_floor_cells()
    test_door_cell_matches_the_wall_the_corridor_pierces()
    test_dungeon_provenance_carries_rooms()
    test_door_cell_vertical_overlap_lands_on_the_breach_cell()
    test_dungeon_doors_lie_on_breached_wall_lines()
    test_cave_entrance_breaches_wall_and_sparse_seeds_never_crash()
    test_non_70_pixels_per_grid_and_png_size_validation_and_svg_safety()
    test_gen_camp_ground_matches_grid_dimensions()
    if FAILED:
        print(f"FAILED: {', '.join(FAILED)}")
        sys.exit(1)
    print("all battlemap tests passed")
