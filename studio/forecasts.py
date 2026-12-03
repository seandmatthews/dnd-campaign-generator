"""Forecast bundles: propose-and-discard projections, never canon.

A forecast runs the REAL engine forward 2-3 weeks on scratch data and
records what it saw — per week, the chronicle and the mechanical diff —
under `simulation/forecasts/<id>/`. It is deliberately NOT a proposal:

  - it never occupies the one pending-proposal slot, so it never blocks
    the next real week;
  - the accept route cannot publish it (there is no accept);
  - the bundles are git-ignored (campaigns/.gitignore) — a projection is
    not canon and not undo-trail material;
  - at most one ACTIVE forecast per campaign; discard flips the status
    and the bundle stays as a receipt of what the DM chose not to keep.

Discarded forecasts are never fed into future prompts.
"""

import datetime
import pathlib
import re
import shutil

import yaml

import spine
from proposals import new_id

SCHEMA_VERSION = 1

# same id discipline proposals._bundle uses: a forecast id arrives from a
# URL path, and on Windows a drive-absolute or .. id would escape the
# forecasts root entirely (Path join replaces the base)
_ID_RE = re.compile(r"[0-9A-Za-z][0-9A-Za-z._-]*")


def _root(d: pathlib.Path) -> pathlib.Path:
    return d / "simulation" / "forecasts"


def _bundle(name: str, forecast_id: str) -> pathlib.Path:
    if (not isinstance(forecast_id, str)
            or not forecast_id
            or not _ID_RE.fullmatch(forecast_id)
            or ".." in forecast_id
            or forecast_id.endswith(".staging")
            or forecast_id != forecast_id.rstrip(" .")
            or spine.windows_hostile_stem(pathlib.Path(forecast_id).stem)):
        raise ForecastInvalidId(f"invalid forecast id: {forecast_id!r}")
    bdir = _root(spine.campaign_dir(name)) / forecast_id
    if not bdir.is_dir() or not (bdir / "manifest.yaml").is_file():
        raise ForecastNotFound(f"no such forecast: {forecast_id}")
    return bdir


class ForecastError(Exception):
    pass


class ForecastNotFound(ForecastError):
    """Unknown forecast id — maps to 404."""


class ForecastInvalidId(ForecastError):
    """Malformed forecast id — maps to 422."""


def create(name: str, *, base_week, weeks: list, run_record: dict) -> str:
    """Stage a forecast bundle. weeks: [{week, title, markdown, diff}].
    Built in a .staging sibling and renamed in at the end: a crash mid-
    write leaves (at worst) an ignored staging dir, never a manifest-less
    orphan bundle pretending to be a forecast. Caller holds the campaign
    lock."""
    root = _root(spine.campaign_dir(name))
    bdir = root / new_id()
    tmp = root / (bdir.name + ".staging")
    tmp.mkdir(parents=True)
    try:
        manifest = {
            "schema_version": SCHEMA_VERSION,
            "forecast_id": bdir.name,
            "kind": "forecast",
            "status": "active",
            "base_week": base_week,
            "weeks_planned": len(weeks),
            "created": datetime.datetime.now(
                datetime.timezone.utc).isoformat(timespec="seconds"),
            "run_record": run_record,
        }
        for w in weeks:
            fn = f"week-{int(w['week']):04d}.yaml"
            (tmp / fn).write_text(spine.dump_yaml(w), encoding="utf-8")
            manifest.setdefault("artifacts", {})[f"week-{w['week']}"] = fn
        spine.write_text_atomic(tmp / "manifest.yaml",
                                spine.dump_yaml(manifest))
        tmp.rename(bdir)  # same volume: the bundle appears complete or not
        return bdir.name
    finally:
        shutil.rmtree(tmp, ignore_errors=True)  # no-op once renamed


def _load_manifest(bdir: pathlib.Path) -> dict | None:
    return spine.read_yaml_dict(bdir / "manifest.yaml")


def find_active(name: str) -> dict | None:
    root = _root(spine.campaign_dir(name))
    if not root.is_dir():
        return None
    for bdir in sorted(root.iterdir(), reverse=True):
        if not bdir.is_dir() or bdir.name.endswith(".staging"):
            continue
        m = _load_manifest(bdir)
        if m and m.get("status") == "active":
            return m
    return None


def load(name: str, forecast_id: str) -> dict:
    """{manifest, weeks: [{week, title, markdown, diff}]} — everything the
    forecast panel renders. Reads disk, so it survives a restart."""
    bdir = _bundle(name, forecast_id)
    manifest = _load_manifest(bdir)
    if not manifest:
        raise ForecastError(f"forecast {forecast_id} is damaged")
    weeks = []
    for fn in sorted(bdir.glob("week-*.yaml")):
        try:
            w = yaml.safe_load(fn.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError, yaml.YAMLError, ValueError) as e:
            raise ForecastError(f"forecast {forecast_id} is damaged: {e}")
        if isinstance(w, dict):
            weeks.append(w)

    def _week_key(w):
        val = w.get("week")
        try:
            return int(val) if val is not None and not isinstance(val, bool) else 0
        except (ValueError, TypeError):
            return 0

    weeks.sort(key=_week_key)
    return {"manifest": manifest, "weeks": weeks}


def set_status(name: str, forecast_id: str, status: str,
               decided_note: str = "") -> dict:
    bdir = _bundle(name, forecast_id)
    manifest = _load_manifest(bdir)
    if not manifest:
        raise ForecastError(f"forecast {forecast_id} is damaged")
    if manifest.get("status") != "active":
        raise ForecastError(
            f"forecast {forecast_id} is {manifest.get('status')!r}, "
            "not active")
    manifest["status"] = status
    if decided_note:
        manifest["decision_note"] = decided_note
    spine.write_text_atomic(bdir / "manifest.yaml", spine.dump_yaml(manifest))
    return manifest
