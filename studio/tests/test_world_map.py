"""POST /maps/world-map — the render-only paths from an EXISTING source.

A JSON dump renders the schematic atlas; a .map save yields FMG's embedded
art; no source at all is 422 (fed-or-refused). No engine is ever invoked:
this route is pure reads of the genesis record by studio/worldmap.py.
"""

import json

from conftest import tiny_fmg_dump, wait_for_job


def test_world_map_422_without_source(client, spine_root):
    # testvale has geography but no world/source.* genesis record
    r = client.post("/api/campaign/testvale/maps/world-map")
    assert r.status_code == 422
    assert "world/source.*" in r.json()["error"]
    assert "fed-or-refused" in r.json()["error"]


def test_world_map_renders_schematic_from_json_dump(client, tmp_spine_root):
    camp = tmp_spine_root / "testvale" / "world"
    camp.mkdir(parents=True, exist_ok=True)
    (camp / "source.json").write_text(
        json.dumps(tiny_fmg_dump("42")), encoding="utf-8")

    r = client.post("/api/campaign/testvale/maps/world-map")
    assert r.status_code == 202
    job = wait_for_job(client, r.json()["job_id"])
    assert job["status"] == "done", job["error"]
    assert job["kind"] == "world-map"
    assert job["result"]["mode"] == "schematic-render"
    assert job["result"]["svg"] == "/campaign-file/testvale/world/map.svg"

    svg = (camp / "map.svg").read_text(encoding="utf-8")
    assert svg.startswith("<svg")
    assert "#aa4040" in svg            # the dump's own state color
    assert 'cx="50.0"' in svg          # the dump's own burg
    # geography untouched by the render
    assert (camp / "geography.yaml").is_file()
    # (serving via /campaign-file is covered by test_files.py and the live
    # sample-campaign flow — the mount binds the real campaigns root at boot)


def test_world_map_hostile_nation_names_stay_valid_xml(tmp_path):
    """The regression: nation names reach <text> verbatim from the FMG dump,
    and 'KNIGHTS & <ROOKS>' made map.svg unparseable (same class as the
    '&' scene-name bug fixed in battlemap.py)."""
    import xml.etree.ElementTree as ET

    import worldmap

    dump = tiny_fmg_dump("42")
    dump["pack"]["states"][1]["name"] = 'Knights & <Rooks> "Test"'
    # the label threshold (_MIN_STATE_CELLS_FOR_LABEL) counts the state
    # column; pad the three columnar arrays consistently so the hostile
    # label actually renders
    pad = worldmap._MIN_STATE_CELLS_FOR_LABEL
    dump["pack"]["cells"]["v"] += [[0, 4, 6]] * pad
    dump["pack"]["cells"]["f"] += [2] * pad
    dump["pack"]["cells"]["state"] += [1] * pad
    out = tmp_path / "map.svg"
    worldmap.render_dump_svg(dump, out)

    svg = out.read_text(encoding="utf-8")
    ET.fromstring(svg)  # raises if the label broke the XML
    assert "KNIGHTS &amp; &lt;ROOKS&gt;" in svg


def test_world_map_extracts_embedded_svg_from_map_save(client, tmp_spine_root):
    camp = tmp_spine_root / "testvale" / "world"
    camp.mkdir(parents=True, exist_ok=True)
    (camp / "source.map").write_text(
        "v1.153.1|3fa|548|878636343|false|878636343|map-01\n"
        '{"seed":"878636343","graph":{"width":100,"height":80}}\n'
        "nameBases...\n"
        '<svg id="map" width="100" height="80" xmlns="http://www.w3.org/2000/svg">'
        '<path d="M0 0L100 80Z" fill="#5b8ea6"/></svg>\n'
        '["positional section"]\n',
        encoding="utf-8")

    r = client.post("/api/campaign/testvale/maps/world-map")
    assert r.status_code == 202
    job = wait_for_job(client, r.json()["job_id"])
    assert job["status"] == "done", job["error"]
    assert job["result"]["mode"] == "fmg-embedded"
    svg = (camp / "map.svg").read_text(encoding="utf-8")
    assert svg.startswith('<svg id="map"')
    assert svg.rstrip().endswith("</svg>")
    assert "nameBases" not in svg  # the save's other sections stay out


def test_world_map_unrenderable_dump_fails_the_job_honestly(client,
                                                            tmp_spine_root):
    camp = tmp_spine_root / "testvale" / "world"
    camp.mkdir(parents=True, exist_ok=True)
    (camp / "source.json").write_text("{}", encoding="utf-8")

    r = client.post("/api/campaign/testvale/maps/world-map")
    assert r.status_code == 202
    job = wait_for_job(client, r.json()["job_id"])
    assert job["status"] == "error"
    assert "unsupported dump" in job["error"]
    assert "cells" in job["error"]


# ---------------- ticket 64: the canon writes are atomic


def test_render_dump_svg_write_is_atomic(tmp_path, monkeypatch):
    """(ticket 64) map.svg is canon written through write_text_atomic: a
    crash mid-plain-write (the poisoned Path.write_text) cannot truncate
    it — a truncated hero used to sit in the campaign until the NEXT
    snapshot committed it under an unrelated message."""
    from conftest import poison_plain_write

    import worldmap

    source = tmp_path / "source.json"
    source.write_text(json.dumps(tiny_fmg_dump("42")), encoding="utf-8")
    poison_plain_write(monkeypatch)
    out = tmp_path / "map.svg"
    info = worldmap.render_world_map(source, out)
    assert info["mode"] == "schematic-render"
    svg = out.read_text(encoding="utf-8")
    assert svg.startswith("<svg") and svg.rstrip().endswith("</svg>")


def test_embedded_svg_write_is_atomic(tmp_path, monkeypatch):
    """(ticket 64) the fmg-embedded path writes atomically too — and the
    atomic write makes the (missing) parent directory itself."""
    from conftest import poison_plain_write

    import worldmap

    source = tmp_path / "source.map"
    source.write_text(
        "v1.153.1|3fa|548|878636343|false|878636343|map-01\n"
        '{"seed":"878636343","graph":{"width":100,"height":80}}\n'
        "nameBases...\n"
        '<svg id="map" width="100" height="80" xmlns="http://www.w3.org/2000/svg">'
        '<path d="M0 0L100 80Z" fill="#5b8ea6"/></svg>\n'
        '["positional section"]\n',
        encoding="utf-8")
    poison_plain_write(monkeypatch)
    out = tmp_path / "world" / "map.svg"  # parent does not exist yet
    info = worldmap.render_world_map(source, out)
    assert info["mode"] == "fmg-embedded"
    assert out.is_file()  # the atomic write made the parent dir
    svg = out.read_text(encoding="utf-8")
    assert svg.startswith('<svg id="map"')
    assert svg.rstrip().endswith("</svg>")


def test_embedded_svg_sanitizes_scripts():
    """Ticket 71: embedded .map SVG strips <script>, <foreignObject>,
    inline on* handlers, and javascript: links."""
    import worldmap
    raw = (
        'header\n<svg xmlns="http://www.w3.org/2000/svg" onload="alert(1)">'
        '<script>evil()</script>'
        '<foreignObject><body onload=x>bad</body></foreignObject>'
        '<a href="javascript:alert(2)"><rect width="10" height="10" '
        'onclick=\'steal()\'/></a></svg>\ntrailer'
    )
    cleaned = worldmap.extract_embedded_svg(raw)
    assert cleaned is not None
    assert "<script" not in cleaned.lower()
    assert "foreignobject" not in cleaned.lower()
    assert "onload" not in cleaned.lower()
    assert "onclick" not in cleaned.lower()
    assert "javascript:" not in cleaned.lower()
    assert "<rect" in cleaned
