from __future__ import annotations
import csv
from pathlib import Path

import json
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import requests

STAC_ROOT = "https://stac.dataspace.copernicus.eu/v1"
TIMEOUT = 60

# PRODUCT_IDS_TEXT = """
# S1A_IW_SLC__1SDV_20250108T092325_20250108T092355_057351_070ED6_4709
# S1A_IW_SLC__1SDV_20250108T092353_20250108T092421_057351_070ED6_9B0C
# S1A_IW_SLC__1SDV_20250108T092419_20250108T092446_057351_070ED6_822B
# S1A_IW_SLC__1SDV_20250108T092443_20250108T092510_057351_070ED6_535C
# S1A_IW_SLC__1SDV_20250113T093128_20250113T093158_057424_0711C2_2503
# S1A_IW_SLC__1SDV_20250113T093156_20250113T093226_057424_0711C2_21FD
# S1A_IW_SLC__1SDV_20250120T092324_20250120T092354_057526_0715C5_9931
# S1A_IW_SLC__1SDV_20250120T092352_20250120T092420_057526_0715C5_0A96
# S1A_IW_SLC__1SDV_20250120T092418_20250120T092445_057526_0715C5_41F0
# S1A_IW_SLC__1SDV_20250120T092442_20250120T092509_057526_0715C5_5AF0
# S1C_IW_SLC__1SDV_20251027T214030_20251027T214102_004753_00962A_B608
# S1C_IW_SLC__1SDV_20260124T214739_20260124T214806_006051_00C224_7B38
# S1C_IW_SLC__1SDV_20260217T214739_20260217T214806_006401_00CE20_4D9A
# """.strip()

def read_product_ids(path: str) -> list[str]:
    p = Path(path)

    if not p.exists():
        raise FileNotFoundError(path)

    if p.suffix.lower() == ".txt":
        with open(p, "r", encoding="utf-8") as f:
            return [line.strip() for line in f if line.strip()]

    if p.suffix.lower() == ".csv":
        ids = []
        with open(p, newline="", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            for row in reader:
                ids.append(row["product_id"].strip())
        return ids

    raise ValueError("Only TXT or CSV supported")

# 문서상 Sentinel-1 SLC 컬렉션 존재
# 실제 배포 ID는 환경에 따라 달라질 수 있으므로 후보를 여럿 둠
S1_COLLECTION_CANDIDATES = [
    "sentinel-1-slc",
    "sentinel-1-slc-iw",
    "sentinel-1-slc-wv",
    "sentinel-1-grd",  # 혹시 오배치 확인용
]


def parse_product_ids(text: str) -> List[str]:
    return [x.strip() for x in text.split() if x.strip()]


def ensure_safe_suffix(name: str) -> str:
    return name if name.endswith(".SAFE") else f"{name}.SAFE"


def stac_get(url: str) -> Optional[Dict[str, Any]]:
    r = requests.get(url, timeout=TIMEOUT)
    if r.status_code == 404:
        return None
    r.raise_for_status()
    return r.json()


def check_collection_exists(collection_id: str) -> bool:
    data = stac_get(f"{STAC_ROOT}/collections/{collection_id}")
    return data is not None


def get_queryables(collection_id: str) -> Dict[str, Any]:
    data = stac_get(f"{STAC_ROOT}/collections/{collection_id}/queryables")
    return data or {}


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

    return cx / (3.0 * area2), cy / (3.0 * area2)


def geometry_center(geom: Optional[Dict[str, Any]]) -> Tuple[Optional[float], Optional[float]]:
    if not geom:
        return None, None
    if geom.get("type") == "Polygon":
        return ring_centroid(geom["coordinates"][0])
    if geom.get("type") == "MultiPolygon":
        return ring_centroid(geom["coordinates"][0][0])
    return None, None


def post_search(filter_obj: Dict[str, Any]) -> List[Dict[str, Any]]:
    payload = {
        "filter-lang": "cql2-json",
        "filter": filter_obj,
        "limit": 5,
    }
    r = requests.post(f"{STAC_ROOT}/search", json=payload, timeout=TIMEOUT)
    r.raise_for_status()
    return r.json().get("features", [])


def exact_item_try(collection_id: str, product_name: str) -> Optional[Dict[str, Any]]:
    for candidate in [product_name, ensure_safe_suffix(product_name)]:
        item = stac_get(f"{STAC_ROOT}/collections/{collection_id}/items/{candidate}")
        if item is not None:
            return item
    return None


def filter_try(collection_id: str, property_name: str, value: str) -> List[Dict[str, Any]]:
    return post_search({
        "op": "and",
        "args": [
            {"op": "=", "args": [{"property": "collection"}, collection_id]},
            {"op": "=", "args": [{"property": property_name}, value]},
        ],
    })


def find_product_stac(product_name: str, valid_collections: List[str], queryables_map: Dict[str, Dict[str, Any]]) -> Tuple[Optional[str], Optional[Dict[str, Any]]]:
    for collection_id in valid_collections:
        item = exact_item_try(collection_id, product_name)
        if item:
            return collection_id, item

        q = queryables_map.get(collection_id, {})
        props = (q.get("properties") or {}).keys()

        candidates = [
            "id",
            "title",
            "s3:product_path",
            "product:name",
            "product:id",
        ]

        values_to_try = [product_name, ensure_safe_suffix(product_name)]

        for prop in candidates:
            if prop not in props and prop != "id":
                continue
            for v in values_to_try:
                try:
                    feats = filter_try(collection_id, prop, v)
                except Exception:
                    feats = []
                if feats:
                    return collection_id, feats[0]

    return None, None


def summarize(product_name: str, collection_id: Optional[str], item: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    if not item:
        return {
            "product_name": product_name,
            "found": False,
            "collection_id": collection_id,
            "item_id": None,
            "datetime": None,
            "center_lon": None,
            "center_lat": None,
            "geometry": None,
        }

    geom = item.get("geometry")
    center_lon, center_lat = geometry_center(geom)
    props = item.get("properties") or {}

    return {
        "product_name": product_name,
        "found": True,
        "collection_id": collection_id,
        "item_id": item.get("id"),
        "datetime": props.get("datetime"),
        "center_lon": center_lon,
        "center_lat": center_lat,
        "geometry": geom,
    }


def write_outputs(rows: List[Dict[str, Any]], out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)

    json_path = out_dir / "stac_product_locations.json"
    csv_path = out_dir / "stac_product_locations.csv"
    geojson_path = out_dir / "stac_product_locations.geojson"

    json_path.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")

    header = ["product_name", "found", "collection_id", "item_id", "datetime", "center_lon", "center_lat"]
    lines = [",".join(header)]
    for r in rows:
        vals = [
            str(r["product_name"] or ""),
            str(r["found"]),
            str(r["collection_id"] or ""),
            str(r["item_id"] or ""),
            str(r["datetime"] or ""),
            "" if r["center_lon"] is None else f"{r['center_lon']:.6f}",
            "" if r["center_lat"] is None else f"{r['center_lat']:.6f}",
        ]
        vals = ['"' + v.replace('"', '""') + '"' for v in vals]
        lines.append(",".join(vals))
    csv_path.write_text("\n".join(lines), encoding="utf-8")

    features = []
    for r in rows:
        if r["found"] and r["geometry"]:
            features.append({
                "type": "Feature",
                "geometry": r["geometry"],
                "properties": {
                    "product_name": r["product_name"],
                    "collection_id": r["collection_id"],
                    "item_id": r["item_id"],
                    "datetime": r["datetime"],
                    "center_lon": r["center_lon"],
                    "center_lat": r["center_lat"],
                }
            })
    geojson_path.write_text(json.dumps({"type": "FeatureCollection", "features": features}, ensure_ascii=False, indent=2), encoding="utf-8")


def main() -> None:
    # products = parse_product_ids(PRODUCT_IDS_TEXT)
    products = read_product_ids("product_ids.txt")
    print(f"[INFO] input products: {len(products)}")

    valid_collections = []
    queryables_map: Dict[str, Dict[str, Any]] = {}

    print("[INFO] checking STAC collection candidates...")
    for cid in S1_COLLECTION_CANDIDATES:
        try:
            ok = check_collection_exists(cid)
        except Exception as e:
            print(f"  - {cid}: ERROR ({e})")
            continue

        if ok:
            valid_collections.append(cid)
            try:
                queryables_map[cid] = get_queryables(cid)
            except Exception:
                queryables_map[cid] = {}
            print(f"  - {cid}: OK")
        else:
            print(f"  - {cid}: not found")

    rows = []
    for i, name in enumerate(products, start=1):
        print(f"[{i}/{len(products)}] STAC search: {name}")
        collection_id, item = find_product_stac(name, valid_collections, queryables_map)
        rows.append(summarize(name, collection_id, item))
        time.sleep(0.05)

    out_dir = Path("stac_product_locations")
    write_outputs(rows, out_dir)

    found_count = sum(1 for r in rows if r["found"])
    print()
    print(f"[DONE] valid collections: {valid_collections}")
    print(f"[DONE] found: {found_count} / {len(rows)}")
    print(f"[DONE] JSON   : {out_dir / 'stac_product_locations.json'}")
    print(f"[DONE] CSV    : {out_dir / 'stac_product_locations.csv'}")
    print(f"[DONE] GeoJSON: {out_dir / 'stac_product_locations.geojson'}")


if __name__ == "__main__":
    main()