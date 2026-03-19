from __future__ import annotations

import json
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import requests

ODATA_URL = "https://catalogue.dataspace.copernicus.eu/odata/v1/Products"
TIMEOUT = 60

PRODUCT_IDS_TEXT = """
S1A_IW_SLC__1SDV_20250108T092325_20250108T092355_057351_070ED6_4709
S1A_IW_SLC__1SDV_20250108T092353_20250108T092421_057351_070ED6_9B0C
S1A_IW_SLC__1SDV_20250108T092419_20250108T092446_057351_070ED6_822B
S1A_IW_SLC__1SDV_20250108T092443_20250108T092510_057351_070ED6_535C
S1A_IW_SLC__1SDV_20250113T093128_20250113T093158_057424_0711C2_2503
S1A_IW_SLC__1SDV_20250113T093156_20250113T093226_057424_0711C2_21FD
S1A_IW_SLC__1SDV_20250120T092324_20250120T092354_057526_0715C5_9931
S1A_IW_SLC__1SDV_20250120T092352_20250120T092420_057526_0715C5_0A96
S1A_IW_SLC__1SDV_20250120T092418_20250120T092445_057526_0715C5_41F0
S1A_IW_SLC__1SDV_20250120T092442_20250120T092509_057526_0715C5_5AF0
S1C_IW_SLC__1SDV_20251027T214030_20251027T214102_004753_00962A_B608
S1C_IW_SLC__1SDV_20260124T214739_20260124T214806_006051_00C224_7B38
S1C_IW_SLC__1SDV_20260217T214739_20260217T214806_006401_00CE20_4D9A
""".strip()


def parse_product_ids(text: str) -> List[str]:
    return [x.strip() for x in text.split() if x.strip()]


def ensure_safe_suffix(name: str) -> str:
    return name if name.endswith(".SAFE") else f"{name}.SAFE"


def ring_centroid(coords: List[List[float]]) -> Tuple[Optional[float], Optional[float]]:
    if not coords:
        return None, None

    pts = coords[:]
    if pts[0] == pts[-1]:
        pts = pts[:-1]

    if len(pts) < 3:
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        return sum(xs) / len(xs), sum(ys) / len(ys)

    area2 = 0.0
    cx = 0.0
    cy = 0.0

    n = len(pts)
    for i in range(n):
        x1, y1 = pts[i]
        x2, y2 = pts[(i + 1) % n]
        cross = x1 * y2 - x2 * y1
        area2 += cross
        cx += (x1 + x2) * cross
        cy += (y1 + y2) * cross

    if abs(area2) < 1e-12:
        xs = [p[0] for p in pts]
        ys = [p[1] for p in pts]
        return sum(xs) / len(xs), sum(ys) / len(ys)

    cx /= (3.0 * area2)
    cy /= (3.0 * area2)
    return cx, cy


def geometry_center(geom: Optional[Dict[str, Any]]) -> Tuple[Optional[float], Optional[float]]:
    if not geom:
        return None, None

    gtype = geom.get("type")
    coords = geom.get("coordinates")

    if gtype == "Polygon" and coords:
        return ring_centroid(coords[0])

    if gtype == "MultiPolygon" and coords:
        return ring_centroid(coords[0][0])

    return None, None


def build_filter(product_name_safe: str) -> str:
    # 성능 위해 SENTINEL-1 조건 추가
    return f"Collection/Name eq 'SENTINEL-1' and Name eq '{product_name_safe}'"


def query_odata_exact(product_name: str) -> Optional[Dict[str, Any]]:
    product_name_safe = ensure_safe_suffix(product_name)

    params = {
        "$filter": build_filter(product_name_safe),
        "$top": 2,
    }
    r = requests.get(ODATA_URL, params=params, timeout=TIMEOUT)
    r.raise_for_status()
    data = r.json()
    values = data.get("value", [])

    if not values:
        return None
    return values[0]


def summarize_product(product_name: str, item: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    if item is None:
        return {
            "product_name": product_name,
            "product_name_safe": ensure_safe_suffix(product_name),
            "found": False,
            "odata_id": None,
            "s3_path": None,
            "content_start": None,
            "content_end": None,
            "center_lon": None,
            "center_lat": None,
            "geofootprint": None,
            "footprint_wkt": None,
        }

    geo = item.get("GeoFootprint")
    center_lon, center_lat = geometry_center(geo)

    content_date = item.get("ContentDate") or {}

    return {
        "product_name": product_name,
        "product_name_safe": item.get("Name"),
        "found": True,
        "odata_id": item.get("Id"),
        "s3_path": item.get("S3Path"),
        "content_start": content_date.get("Start"),
        "content_end": content_date.get("End"),
        "center_lon": center_lon,
        "center_lat": center_lat,
        "geofootprint": geo,
        "footprint_wkt": item.get("Footprint"),
    }


def write_outputs(rows: List[Dict[str, Any]], out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)

    json_path = out_dir / "odata_product_locations.json"
    csv_path = out_dir / "odata_product_locations.csv"
    geojson_path = out_dir / "odata_product_locations.geojson"
    missing_path = out_dir / "odata_not_found.txt"

    json_path.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")

    header = [
        "product_name",
        "product_name_safe",
        "found",
        "odata_id",
        "content_start",
        "content_end",
        "center_lon",
        "center_lat",
        "s3_path",
        "footprint_wkt",
    ]

    lines = [",".join(header)]
    for r in rows:
        vals = [
            str(r["product_name"] or ""),
            str(r["product_name_safe"] or ""),
            str(r["found"]),
            str(r["odata_id"] or ""),
            str(r["content_start"] or ""),
            str(r["content_end"] or ""),
            "" if r["center_lon"] is None else f"{r['center_lon']:.6f}",
            "" if r["center_lat"] is None else f"{r['center_lat']:.6f}",
            str(r["s3_path"] or ""),
            str(r["footprint_wkt"] or ""),
        ]
        vals = ['"' + v.replace('"', '""') + '"' for v in vals]
        lines.append(",".join(vals))

    csv_path.write_text("\n".join(lines), encoding="utf-8")

    features = []
    for r in rows:
        if r["found"] and r["geofootprint"]:
            features.append({
                "type": "Feature",
                "geometry": r["geofootprint"],
                "properties": {
                    "product_name": r["product_name"],
                    "product_name_safe": r["product_name_safe"],
                    "odata_id": r["odata_id"],
                    "content_start": r["content_start"],
                    "content_end": r["content_end"],
                    "center_lon": r["center_lon"],
                    "center_lat": r["center_lat"],
                }
            })

    fc = {"type": "FeatureCollection", "features": features}
    geojson_path.write_text(json.dumps(fc, ensure_ascii=False, indent=2), encoding="utf-8")

    missing = [r["product_name"] for r in rows if not r["found"]]
    missing_path.write_text("\n".join(missing), encoding="utf-8")


def main() -> None:
    products = parse_product_ids(PRODUCT_IDS_TEXT)
    print(f"[INFO] input products: {len(products)}")

    rows: List[Dict[str, Any]] = []
    for i, name in enumerate(products, start=1):
        print(f"[{i}/{len(products)}] OData search: {name}")
        try:
            item = query_odata_exact(name)
        except Exception as e:
            print(f"  [ERROR] {name}: {e}")
            item = None

        rows.append(summarize_product(name, item))
        time.sleep(0.05)

    out_dir = Path("odata_product_locations")
    write_outputs(rows, out_dir)

    found_count = sum(1 for r in rows if r["found"])
    print()
    print(f"[DONE] found: {found_count} / {len(rows)}")
    print(f"[DONE] JSON   : {out_dir / 'odata_product_locations.json'}")
    print(f"[DONE] CSV    : {out_dir / 'odata_product_locations.csv'}")
    print(f"[DONE] GeoJSON: {out_dir / 'odata_product_locations.geojson'}")
    print(f"[DONE] Missing: {out_dir / 'odata_not_found.txt'}")


if __name__ == "__main__":
    main()