
"""Export one area sweep to a formatted Excel workbook.

Usage:
    python export_area_xlsx.py <sweep_id> [output.xlsx]

Produces two sheets:
  * POIs    — one row per resolved place, with the source columns filled in for
              whichever providers actually hold it.
  * Summary — the run's parameters, per-provider totals and category breakdown, so
              the workbook can be read on its own without the application.
"""
from __future__ import annotations

import sys
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from sqlalchemy import select

from discovery_engine.database import SessionLocal
from discovery_engine.models import AreaCluster, AreaSweep, ProviderPlace
from discovery_engine.services.taxonomy import CATEGORY_LABELS, UnifiedCategory

HEADER_FILL = PatternFill("solid", fgColor="17324D")
HEADER_FONT = Font(color="FFFFFF", bold=True, size=10)
TITLE_FONT = Font(bold=True, size=12)

COLUMNS = [
    ("Name", 38), ("Category", 20), ("Address", 52), ("City", 20),
    ("Latitude", 12), ("Longitude", 12), ("Phone", 18), ("Website", 30),
    ("In HERE", 9), ("In Google", 10), ("In Grab", 9),
    ("Presence", 20), ("Provider place ID", 46), ("Provider categories", 46),
]


def _category_label(value: str) -> str:
    try:
        return CATEGORY_LABELS[UnifiedCategory(value)]
    except (ValueError, KeyError):
        return value or "Unclassified"


def export(sweep_id: int, out_path: Path) -> Path:
    db = SessionLocal()
    try:
        sweep = db.get(AreaSweep, sweep_id)
        if sweep is None:
            raise SystemExit(f"No area sweep with id {sweep_id}")

        clusters = db.scalars(
            select(AreaCluster).where(AreaCluster.sweep_id == sweep_id).order_by(AreaCluster.id)
        ).all()
        ids = {
            pid for c in clusters
            for pid in (c.here_place_id, c.google_place_id, c.grab_place_id) if pid
        }
        places = {
            p.id: p for p in
            (db.scalars(select(ProviderPlace).where(ProviderPlace.id.in_(ids))).all() if ids else [])
        }

        book = Workbook()
        sheet = book.active
        sheet.title = "POIs"

        for index, (title, width) in enumerate(COLUMNS, start=1):
            cell = sheet.cell(row=1, column=index, value=title)
            cell.fill, cell.font = HEADER_FILL, HEADER_FONT
            cell.alignment = Alignment(vertical="center")
            sheet.column_dimensions[get_column_letter(index)].width = width
        sheet.freeze_panes = "A2"

        for row_index, cluster in enumerate(clusters, start=2):
            here = places.get(cluster.here_place_id)
            google = places.get(cluster.google_place_id)
            grab = places.get(cluster.grab_place_id)
            # Prefer whichever provider actually carries contact detail.
            primary = google or here or grab
            values = [
                cluster.display_name or (primary.name if primary else ""),
                _category_label(cluster.unified_category),
                cluster.address or (primary.address if primary else ""),
                (primary.city if primary else "") or "",
                cluster.lat, cluster.lng,
                (primary.phone_e164 if primary else "") or "",
                (primary.website if primary else "") or "",
                "YES" if here else "", "YES" if google else "", "YES" if grab else "",
                cluster.bucket.value.replace("_", " ").title(),
                (primary.provider_place_id if primary else "") or "",
                ", ".join((primary.categories or [])[:6]) if primary else "",
            ]
            for column_index, value in enumerate(values, start=1):
                sheet.cell(row=row_index, column=column_index, value=value)

        sheet.auto_filter.ref = f"A1:{get_column_letter(len(COLUMNS))}{max(sheet.max_row, 1)}"

        # --- Summary sheet -------------------------------------------------
        info = book.create_sheet("Summary")
        info.column_dimensions["A"].width = 34
        info.column_dimensions["B"].width = 54
        line = 1

        def put(label: str, value, bold: bool = False) -> None:
            nonlocal line
            cell = info.cell(row=line, column=1, value=label)
            cell.font = TITLE_FONT if bold else Font(bold=True, size=10)
            info.cell(row=line, column=2, value=value)
            line += 1

        put("Area sweep", sweep.label, bold=True)
        put("Mode", "Single-source inventory" if len(set(sweep.providers or [])) < 2 else "Comparison")
        put("Centre", f"{sweep.center_lat}, {sweep.center_lng}")
        put("Radius (m)", sweep.radius_m)
        put("Providers swept", ", ".join(sweep.providers or []))
        put("Categories", "All" if not sweep.categories else ", ".join(sweep.categories))
        put("Status", sweep.status.value)
        put("API calls", sweep.api_calls)
        put("Cost (USD)", "unpriced" if sweep.actual_cost_usd is None else sweep.actual_cost_usd)
        put("Places in workbook", len(clusters))
        if sweep.partial_providers:
            put("Partial coverage", ", ".join(sweep.partial_providers))
        line += 1

        put("Records per provider", "", bold=True)
        for provider, count in (sweep.provider_counts or {}).items():
            put(f"  {provider}", count)
        line += 1

        put("Places by category", "", bold=True)
        matrix = sweep.category_matrix or {}
        for key in sorted(matrix, key=lambda k: -(matrix[k].get("clusters") or 0)):
            put(f"  {_category_label(key)}", matrix[key].get("clusters", 0))

        if len(set(sweep.providers or [])) < 2:
            line += 1
            put("Note", "One provider was swept, so this workbook is an inventory of that "
                        "map's records. It makes no claim about what other providers hold.")

        out_path.parent.mkdir(parents=True, exist_ok=True)
        book.save(out_path)
        return out_path
    finally:
        db.close()


if __name__ == "__main__":
    if len(sys.argv) < 2:
        raise SystemExit(__doc__)
    sweep_id = int(sys.argv[1])
    target = Path(sys.argv[2]) if len(sys.argv) > 2 else Path(f"area_sweep_{sweep_id}.xlsx")
    written = export(sweep_id, target)
    print(f"Wrote {written.resolve()}")
