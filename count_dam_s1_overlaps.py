from __future__ import annotations

import csv
import json
import xml.etree.ElementTree as ET
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from shapely.geometry import Polygon, shape

# =========================================================
# INPUT PATHS
# =========================================================

ALL_PRODUCTS_JSON = Path(r"F:\06_SAR_system\sentinel-1_DAM\output_partitioned_stac\master\all_products.json")
KML_DIR = Path(r"E:\~K-water_지상국\~활용기술\2_2단계 사업(2024-2026)\3_활용시스템\~학술용역_활용산출물_알고리즘\dam_AOI\dam_AOI")

# =========================================================
# OUTPUT PATHS
# =========================================================
OUT_DIR = Path(r"F:\06_SAR_system\sentinel-1_DAM\dam_overlap_results2")
SUMMARY_CSV = OUT_DIR / "dam_s1_overlap_summary.csv"
DETAIL_CSV = OUT_DIR / "dam_s1_overlap_detail.csv"
STATS_CSV = OUT_DIR / "dam_s1_overlap_stats.csv"

KML_NS = {"kml": "http://www.opengis.net/kml/2.2"}


def parse_datetime_safe(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None

    text = value.strip()
    if not text:
        return None

    # e.g. 2025-01-08T09:23:25.767368Z
    if text.endswith("Z"):
        text = text[:-1]

    fmts = [
        "%Y-%m-%dT%H:%M:%S.%f",
        "%Y-%m-%dT%H:%M:%S",
        "%Y%m%dT%H%M%S",
    ]

    for fmt in fmts:
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            pass

    return None


def get_scene_datetime(row: Dict) -> Optional[datetime]:
    candidates = [
        row.get("content_start"),
        row.get("datetime"),
        row.get("start_time_from_name"),
    ]
    for c in candidates:
        dt = parse_datetime_safe(c)
        if dt is not None:
            return dt
    return None


def read_kml_polygon(kml_path: Path) -> Tuple[str, Polygon]:
    root = ET.parse(kml_path).getroot()

    placemark = root.find(".//kml:Placemark", KML_NS)
    if placemark is None:
        raise ValueError("No Placemark found")

    name_el = placemark.find("kml:name", KML_NS)
    dam_name = name_el.text.strip() if name_el is not None and name_el.text else kml_path.stem

    coords_el = placemark.find(".//kml:Polygon//kml:coordinates", KML_NS)
    if coords_el is None or not coords_el.text:
        raise ValueError("No Polygon coordinates found")

    coords: List[Tuple[float, float]] = []
    for token in coords_el.text.strip().split():
        parts = token.split(",")
        lon = float(parts[0])
        lat = float(parts[1])
        coords.append((lon, lat))

    poly = Polygon(coords)
    if not poly.is_valid:
        poly = poly.buffer(0)

    return dam_name, poly


def load_products(json_path: Path) -> List[Dict]:
    rows = json.loads(json_path.read_text(encoding="utf-8"))
    if not isinstance(rows, list):
        raise ValueError(f"Expected list JSON: {json_path}")

    valid_rows: List[Dict] = []
    for r in rows:
        if not isinstance(r, dict):
            continue
        geom = r.get("geometry")
        if not isinstance(geom, dict):
            continue
        valid_rows.append(r)

    return valid_rows


def safe_str(value: object) -> str:
    return "" if value is None else str(value)


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    products = load_products(ALL_PRODUCTS_JSON)
    product_geoms: List[Tuple[Dict, object]] = []

    for r in products:
        try:
            geom = shape(r["geometry"])
            product_geoms.append((r, geom))
        except Exception:
            continue

    print(f"[INFO] Product rows with geometry: {len(product_geoms)}")

    summary_rows: List[Dict] = []
    detail_rows: List[Dict] = []
    stats_rows: List[Dict] = []

    kml_files = sorted(KML_DIR.glob("*.kml"))
    print(f"[INFO] KML files found: {len(kml_files)}")

    for idx, kml_path in enumerate(kml_files, start=1):
        print(f"[{idx}/{len(kml_files)}] Processing: {kml_path.name}")

        try:
            dam_name, dam_poly = read_kml_polygon(kml_path)
        except Exception as e:
            err = f"ERROR: {e}"
            summary_rows.append({
                "kml_file": kml_path.name,
                "dam_name": kml_path.stem,
                "overlap_count": "",
                "first_scene": "",
                "last_scene": "",
                "s1a_count": "",
                "s1c_count": "",
                "iw_count": "",
                "ew_count": "",
                "status": err,
            })
            continue

        matched_rows: List[Dict] = []
        matched_datetimes: List[datetime] = []
        platform_counter: Counter = Counter()
        mode_counter: Counter = Counter()

        for row, scene_geom in product_geoms:
            try:
                if scene_geom.intersects(dam_poly):
                    matched_rows.append(row)

                    dt = get_scene_datetime(row)
                    if dt is not None:
                        matched_datetimes.append(dt)

                    platform_counter[safe_str(row.get("platform", "UNKNOWN"))] += 1
                    mode_counter[safe_str(row.get("mode", "UNKNOWN"))] += 1
            except Exception:
                continue

        matched_rows_sorted = sorted(
            matched_rows,
            key=lambda r: (
                get_scene_datetime(r) or datetime.max,
                safe_str(r.get("product_name")),
            ),
        )

        first_scene = min(matched_datetimes).isoformat() if matched_datetimes else ""
        last_scene = max(matched_datetimes).isoformat() if matched_datetimes else ""

        summary_rows.append({
            "kml_file": kml_path.name,
            "dam_name": dam_name,
            "overlap_count": len(matched_rows),
            "first_scene": first_scene,
            "last_scene": last_scene,
            "s1a_count": platform_counter.get("S1A", 0),
            "s1c_count": platform_counter.get("S1C", 0),
            "iw_count": mode_counter.get("IW", 0),
            "ew_count": mode_counter.get("EW", 0),
            "status": "OK",
        })

        stats_rows.append({
            "kml_file": kml_path.name,
            "dam_name": dam_name,
            "overlap_count": len(matched_rows),
            "first_scene": first_scene,
            "last_scene": last_scene,
            "s1a_count": platform_counter.get("S1A", 0),
            "s1c_count": platform_counter.get("S1C", 0),
            "iw_count": mode_counter.get("IW", 0),
            "ew_count": mode_counter.get("EW", 0),
        })

        for row in matched_rows_sorted:
            detail_rows.append({
                "kml_file": kml_path.name,
                "dam_name": dam_name,
                "product_name": safe_str(row.get("product_name")),
                "product_name_safe": safe_str(row.get("product_name_safe")),
                "lookup_source": safe_str(row.get("lookup_source")),
                "platform": safe_str(row.get("platform")),
                "mode": safe_str(row.get("mode")),
                "relative_orbit": safe_str(row.get("relative_orbit")),
                "orbit_direction": safe_str(row.get("orbit_direction")),
                "absolute_orbit": safe_str(row.get("absolute_orbit")),
                "content_start": safe_str(row.get("content_start")),
                "content_end": safe_str(row.get("content_end")),
                "datetime": safe_str(row.get("datetime")),
                "center_lon": safe_str(row.get("center_lon")),
                "center_lat": safe_str(row.get("center_lat")),
            })

    # write summary
    with open(SUMMARY_CSV, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(
            f,
            fieldnames=[
                "kml_file",
                "dam_name",
                "overlap_count",
                "first_scene",
                "last_scene",
                "s1a_count",
                "s1c_count",
                "iw_count",
                "ew_count",
                "status",
            ],
        )
        writer.writeheader()
        writer.writerows(summary_rows)

    # write detail
    with open(DETAIL_CSV, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(
            f,
            fieldnames=[
                "kml_file",
                "dam_name",
                "product_name",
                "product_name_safe",
                "lookup_source",
                "platform",
                "mode",
                "relative_orbit",
                "orbit_direction",
                "absolute_orbit",
                "content_start",
                "content_end",
                "datetime",
                "center_lon",
                "center_lat",
            ],
        )
        writer.writeheader()
        writer.writerows(detail_rows)

    # write stats
    with open(STATS_CSV, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(
            f,
            fieldnames=[
                "kml_file",
                "dam_name",
                "overlap_count",
                "first_scene",
                "last_scene",
                "s1a_count",
                "s1c_count",
                "iw_count",
                "ew_count",
            ],
        )
        writer.writeheader()
        writer.writerows(stats_rows)

    print()
    print(f"[DONE] Summary CSV : {SUMMARY_CSV}")
    print(f"[DONE] Detail CSV  : {DETAIL_CSV}")
    print(f"[DONE] Stats CSV   : {STATS_CSV}")
    print(f"[INFO] Dam count   : {len(summary_rows)}")
    print(f"[INFO] Detail rows : {len(detail_rows)}")


if __name__ == "__main__":
    main()