"""Compare two single-provider area sweeps and write three workbooks.

    python compare_two_sweeps.py <base_sweep_id> <other_sweep_id> [output_dir]

The base sweep's provider is treated as the reference. Output:

    1_only_in_<BASE>.xlsx    places the base has that the other does not
    2_only_in_<OTHER>.xlsx   places the other has that the base does not
    3_common.xlsx            places both have, paired, with the match evidence

No provider APIs are called: this runs entirely on records already collected.

The two sweeps must cover the same circle, or the "only in" lists are meaningless —
a place absent from the other sweep because it was never searched is not a gap. The
script refuses to run if the centres or radii differ.
"""
from __future__ import annotations

import sys
from pathlib import Path

from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill
from openpyxl.utils import get_column_letter
from sqlalchemy import select

from discovery_engine.config import get_settings
from discovery_engine.database import SessionLocal
from discovery_engine.models import AreaSweep, Provider, ProviderPlace
from discovery_engine.services.geo import haversine_m
from discovery_engine.services.three_way import build_clusters
from discovery_engine.services.taxonomy import CATEGORY_LABELS, UnifiedCategory

HEADER_FILL = PatternFill("solid", fgColor="17324D")
HEADER_FONT = Font(color="FFFFFF", bold=True, size=10)

SINGLE_COLUMNS = [
    ("Name", 40), ("Category", 20), ("Address", 54), ("City", 20),
    ("Latitude", 12), ("Longitude", 12), ("Phone", 18), ("Website", 30),
    ("Provider place ID", 46), ("Provider categories", 46),
]
PAIR_COLUMNS = [
    ("Category", 20),
    ("Base name", 34), ("Other name", 34),
    ("Distance apart (m)", 17), ("Match score", 12),
    ("Address", 50), ("City", 18),
    ("Latitude", 12), ("Longitude", 12),
    ("Phone", 18), ("Website", 28),
]


def _label(value: str | None) -> str:
    try:
        return CATEGORY_LABELS[UnifiedCategory(value)]
    except (ValueError, KeyError):
        return value or "Unclassified"


def _header(sheet, columns) -> None:
    for index, (title, width) in enumerate(columns, start=1):
        cell = sheet.cell(row=1, column=index, value=title)
        cell.fill, cell.font = HEADER_FILL, HEADER_FONT
        sheet.column_dimensions[get_column_letter(index)].width = width
    sheet.freeze_panes = "A2"


def _finish(sheet, columns) -> None:
    sheet.auto_filter.ref = f"A1:{get_column_letter(len(columns))}{max(sheet.max_row, 1)}"


def _note_sheet(book, lines: list[tuple[str, object]]) -> None:
    info = book.create_sheet("About")
    info.column_dimensions["A"].width = 30
    info.column_dimensions["B"].width = 88
    for row, (label, value) in enumerate(lines, start=1):
        info.cell(row=row, column=1, value=label).font = Font(bold=True, size=10)
        info.cell(row=row, column=2, value=value)


def _single_row(place) -> list:
    return [
        place.name, _label(place.unified_category), place.address, place.city,
        place.lat, place.lng, place.phone_e164 or "", place.website or "",
        place.provider_place_id, ", ".join((place.categories or [])[:6]),
    ]


def main() -> None:
    if len(sys.argv) < 3:
        raise SystemExit(__doc__)
    base_id, other_id = int(sys.argv[1]), int(sys.argv[2])
    out_dir = Path(sys.argv[3]) if len(sys.argv) > 3 else Path(".")
    settings = get_settings()

    db = SessionLocal()
    try:
        base_sweep, other_sweep = db.get(AreaSweep, base_id), db.get(AreaSweep, other_id)
        for sweep, sid in ((base_sweep, base_id), (other_sweep, other_id)):
            if sweep is None:
                raise SystemExit(f"No area sweep with id {sid}")

        # Comparing different areas would manufacture gaps out of thin air.
        if (round(base_sweep.center_lat, 5) != round(other_sweep.center_lat, 5)
                or round(base_sweep.center_lng, 5) != round(other_sweep.center_lng, 5)
                or round(base_sweep.radius_m) != round(other_sweep.radius_m)):
            raise SystemExit(
                "Refusing to compare: the two sweeps cover different circles.\n"
                f"  sweep {base_id}: {base_sweep.center_lat},{base_sweep.center_lng} r={base_sweep.radius_m}\n"
                f"  sweep {other_id}: {other_sweep.center_lat},{other_sweep.center_lng} r={other_sweep.radius_m}"
            )

        def places_of(sweep) -> tuple[Provider, list]:
            """The sweep's places, trimmed exactly as the sweep itself trimmed them.

            Tiles on the circle's edge reach outside it, so a sweep collects far more
            raw records than the area contains — 9,234 raw for 1,541 inside a 400 m
            circle. Comparing untrimmed sets would count places neither provider was
            asked about and inflate every "only in" list several-fold.
            """
            provider = Provider((sweep.providers or [None])[0])
            rows = db.scalars(select(ProviderPlace).where(
                ProviderPlace.area_sweep_id == sweep.id,
                ProviderPlace.provider == provider,
                ProviderPlace.in_scope.is_(True),
                ProviderPlace.lat.is_not(None),
                ProviderPlace.lng.is_not(None),
            )).all()
            wanted = set(sweep.categories or []) or None
            inside = [
                row for row in rows
                if haversine_m(sweep.center_lat, sweep.center_lng, row.lat, row.lng) <= sweep.radius_m
                and (wanted is None or row.unified_category in wanted)
            ]
            print(f"  {provider.value}: {len(rows)} raw -> {len(inside)} inside the circle")
            return provider, inside

        base_provider, base_places = places_of(base_sweep)
        other_provider, other_places = places_of(other_sweep)

        clusters, contested = build_clusters(
            {base_provider: base_places, other_provider: other_places},
            auto_threshold=settings.match_auto_threshold,
            possible_threshold=settings.match_possible_threshold,
            max_distance_m=settings.match_max_distance_m,
        )

        base_only, other_only, common = [], [], []
        for cluster in clusters:
            has_base = base_provider in cluster.members
            has_other = other_provider in cluster.members
            if has_base and has_other:
                common.append(cluster)
            elif has_base:
                base_only.append(cluster)
            else:
                other_only.append(cluster)

        shared = (
            ("Base provider", base_provider.value),
            ("Compared against", other_provider.value),
            ("Area centre", f"{base_sweep.center_lat}, {base_sweep.center_lng}"),
            ("Radius (m)", base_sweep.radius_m),
            ("Matching rule", f"score >= {settings.match_auto_threshold}, "
                              f"max {settings.match_max_distance_m:.0f} m apart, on name + "
                              "coordinates + phone + website + address together"),
            ("Records compared", f"{base_provider.value} {len(base_places)} vs "
                                 f"{other_provider.value} {len(other_places)}"),
            ("Result", f"{len(common)} common, {len(base_only)} only in {base_provider.value}, "
                       f"{len(other_only)} only in {other_provider.value}"),
            ("Contested pairs", f"{len(contested)} scored as a match but were refused because "
                                "one record was already claimed by a stronger pair"),
            ("Caveat", "Both sweeps covered the same circle, so a gap means that provider's own "
                       "search did not return the place. It does NOT mean the business is absent "
                       "from that provider — proving absence needs a targeted probe per record."),
        )
        out_dir.mkdir(parents=True, exist_ok=True)
        written = []

        # --- 1 & 2: exclusive lists ----------------------------------------
        for clusters_subset, provider, index in (
            (base_only, base_provider, 1),
            (other_only, other_provider, 2),
        ):
            book = Workbook()
            sheet = book.active
            sheet.title = f"Only in {provider.value}"[:31]
            _header(sheet, SINGLE_COLUMNS)
            for row_index, cluster in enumerate(sorted(
                    clusters_subset, key=lambda c: (c.unified_category, c.members[provider].name)), start=2):
                for column_index, value in enumerate(_single_row(cluster.members[provider]), start=1):
                    sheet.cell(row=row_index, column=column_index, value=value)
            _finish(sheet, SINGLE_COLUMNS)
            other = other_provider if provider == base_provider else base_provider
            _note_sheet(book, (
                ("This file", f"Places {provider.value} returned that {other.value} did not"),
                ("Rows", len(clusters_subset)),
                *shared,
            ))
            path = out_dir / f"{index}_only_in_{provider.value}.xlsx"
            book.save(path)
            written.append((path, len(clusters_subset)))

        # --- 3: common, paired ---------------------------------------------
        book = Workbook()
        sheet = book.active
        sheet.title = "Common"
        _header(sheet, PAIR_COLUMNS)
        for row_index, cluster in enumerate(sorted(
                common, key=lambda c: (c.unified_category, c.members[base_provider].name)), start=2):
            left, right = cluster.members[base_provider], cluster.members[other_provider]
            evidence = next(iter((cluster.evidence or {}).values()), {})
            contact = left if left.phone_e164 or left.website else right
            values = [
                _label(cluster.unified_category), left.name, right.name,
                evidence.get("distance_m"), evidence.get("score"),
                left.address or right.address, left.city or right.city,
                left.lat, left.lng,
                contact.phone_e164 or "", contact.website or "",
            ]
            for column_index, value in enumerate(values, start=1):
                sheet.cell(row=row_index, column=column_index, value=value)
        _finish(sheet, PAIR_COLUMNS)
        _note_sheet(book, (
            ("This file", f"Places held by BOTH {base_provider.value} and {other_provider.value}"),
            ("Rows", len(common)),
            ("Columns", "Both providers' names are shown side by side with how far apart their "
                        "coordinates are and the score that justified the match."),
            *shared,
        ))
        path = out_dir / "3_common.xlsx"
        book.save(path)
        written.append((path, len(common)))

        print()
        for path, count in written:
            print(f"  {count:>5} rows  {path.resolve()}")
    finally:
        db.close()


if __name__ == "__main__":
    main()
