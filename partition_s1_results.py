from __future__ import annotations

import argparse
import csv
import json
import re
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional


def load_rows(json_path: Path) -> List[Dict[str, Any]]:
    data = json.loads(json_path.read_text(encoding="utf-8"))

    if isinstance(data, list):
        return [x for x in data if isinstance(x, dict)]

    if isinstance(data, dict):
        # 혹시 FeatureCollection 형태면 properties + geometry로 변환
        if data.get("type") == "FeatureCollection":
            rows: List[Dict[str, Any]] = []
            for feat in data.get("features", []):
                if not isinstance(feat, dict):
                    continue
                row = dict(feat.get("properties", {}))
                if feat.get("geometry") is not None:
                    row["geometry"] = feat["geometry"]
                rows.append(row)
            return rows

    raise ValueError(f"Unsupported JSON structure: {json_path}")


def strip_safe_suffix(name: str) -> str:
    return name[:-5] if name.endswith(".SAFE") else name


def normalize_product_name(row: Dict[str, Any]) -> Optional[str]:
    candidates = [
        row.get("product_name"),
        row.get("product_id"),
        row.get("product_name_safe"),
        row.get("Name"),
        row.get("id"),
        row.get("item_id"),
    ]

    for c in candidates:
        if isinstance(c, str) and c.strip():
            name = c.strip()
            if name.startswith("S1"):
                return strip_safe_suffix(name)

    return None


def parse_product_name(product_name: str) -> Dict[str, Optional[str]]:
    """
    Example
    -------
    S1A_IW_SLC__1SDV_20250108T092325_20250108T092355_057351_070ED6_4709
    """
    name = strip_safe_suffix(product_name)
    parts = name.split("_")

    result: Dict[str, Optional[str]] = {
        "platform": None,
        "mode": None,
        "product_type": None,
        "resolution_class": None,
        "processing_level": None,
        "product_class": None,
        "polarisation": None,
        "start_time_from_name": None,
        "end_time_from_name": None,
        "absolute_orbit": None,
        "mission_data_take_id": None,
        "product_unique_id": None,
    }

    # Sentinel-1 product naming 실제 split 기준
    # e.g. S1A_IW_SLC__1SDV_20250108T092325_20250108T092355_057351_070ED6_4709
    # [0] S1A
    # [1] IW
    # [2] SLC
    # [3] ""
    # [4] 1SDV
    # [5] start
    # [6] end
    # [7] abs orbit
    # [8] datatake
    # [9] unique id

    if len(parts) >= 10:
        result["platform"] = parts[0]
        result["mode"] = parts[1]
        result["product_type"] = parts[2]

        pol = parts[4]
        result["polarisation"] = pol

        # 1SDV -> level/class info를 느슨하게 분리
        if len(pol) >= 4:
            result["processing_level"] = pol[0]   # 1
            result["product_class"] = pol[1]      # S
            result["resolution_class"] = pol[2]   # D
            # pol[3] = V/H/...
        result["start_time_from_name"] = parts[5]
        result["end_time_from_name"] = parts[6]
        result["absolute_orbit"] = parts[7]
        result["mission_data_take_id"] = parts[8]
        result["product_unique_id"] = parts[9]

    return result


def sanitize_component(value: Optional[str]) -> str:
    if value is None:
        return "UNKNOWN"
    text = str(value).strip()
    if not text:
        return "UNKNOWN"
    text = re.sub(r"[^A-Za-z0-9_\-]+", "_", text)
    return text or "UNKNOWN"


def first_non_empty(row: Dict[str, Any], keys: Iterable[str]) -> Optional[Any]:
    for k in keys:
        v = row.get(k)
        if v is None:
            continue
        if isinstance(v, str) and not v.strip():
            continue
        return v
    return None


def normalize_direction(value: Optional[Any]) -> str:
    if value is None:
        return "UNKNOWN"

    text = str(value).strip().upper()
    if not text:
        return "UNKNOWN"

    mapping = {
        "ASC": "ASCENDING",
        "ASCENDING": "ASCENDING",
        "DESC": "DESCENDING",
        "DESCENDING": "DESCENDING",
        "A": "ASCENDING",
        "D": "DESCENDING",
    }
    return mapping.get(text, sanitize_component(text))


def normalize_relative_orbit(value: Optional[Any]) -> str:
    if value is None:
        return "UNKNOWN"

    text = str(value).strip()
    if not text:
        return "UNKNOWN"

    # 숫자만 들어오면 R058 형태로 통일
    if text.isdigit():
        return f"R{int(text):03d}"

    m = re.fullmatch(r"[Rr]?(\d+)", text)
    if m:
        return f"R{int(m.group(1)):03d}"

    return sanitize_component(text)


def get_geometry(row: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    geom = row.get("geofootprint")
    if isinstance(geom, dict):
        return geom

    geom = row.get("geometry")
    if isinstance(geom, dict):
        return geom

    geo = row.get("GeoFootprint")
    if isinstance(geo, dict):
        return geo

    return None


def enrich_row(row: Dict[str, Any]) -> Dict[str, Any]:
    out = dict(row)

    product_name = normalize_product_name(out)
    out["product_name"] = product_name

    parsed: Dict[str, Optional[str]] = {}
    if product_name:
        parsed = parse_product_name(product_name)

    for k, v in parsed.items():
        if out.get(k) in (None, ""):
            out[k] = v

    # platform/mode 재보정
    if out.get("platform") in (None, "") and product_name:
        out["platform"] = parsed.get("platform")
    if out.get("mode") in (None, "") and product_name:
        out["mode"] = parsed.get("mode")

    # relative orbit 후보 키들
    rel_orbit = first_non_empty(
        out,
        [
            "relative_orbit",
            "sat:relative_orbit",
            "sar:relative_orbit",
            "orbitnumber_rel",
            "relativeOrbitNumber",
            "relativeOrbitNumber_start",
            "relativeOrbitNumber_stop",
        ],
    )
    out["relative_orbit"] = normalize_relative_orbit(rel_orbit)

    # ascending / descending 후보 키들
    orbit_dir = first_non_empty(
        out,
        [
            "orbit_direction",
            "sat:orbit_state",
            "orbitState",
            "orbitDirection",
            "pass_direction",
            "direction",
        ],
    )
    out["orbit_direction"] = normalize_direction(orbit_dir)

    # geometry 표준화
    geom = get_geometry(out)
    if geom is not None:
        out["geometry"] = geom

    # platform, mode가 끝까지 없으면 UNKNOWN
    out["platform"] = sanitize_component(out.get("platform"))
    out["mode"] = sanitize_component(out.get("mode"))

    return out


def enrich_rows(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [enrich_row(r) for r in rows]


def write_json(rows: List[Dict[str, Any]], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")


def write_csv(rows: List[Dict[str, Any]], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)

    if not rows:
        path.write_text("", encoding="utf-8")
        return

    # geometry dict는 csv에서 문자열화
    serializable_rows: List[Dict[str, Any]] = []
    fieldnames_set = set()

    for row in rows:
        converted: Dict[str, Any] = {}
        for k, v in row.items():
            if isinstance(v, (dict, list)):
                converted[k] = json.dumps(v, ensure_ascii=False)
            else:
                converted[k] = v
            fieldnames_set.add(k)
        serializable_rows.append(converted)

    fieldnames = sorted(fieldnames_set)

    with open(path, "w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(serializable_rows)


def write_geojson(rows: List[Dict[str, Any]], path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)

    features: List[Dict[str, Any]] = []

    for row in rows:
        geom = get_geometry(row)
        if geom is None:
            continue

        props = {}
        for k, v in row.items():
            if k in {"geometry", "geofootprint", "GeoFootprint"}:
                continue
            if isinstance(v, (dict, list)):
                props[k] = json.dumps(v, ensure_ascii=False)
            else:
                props[k] = v

        features.append(
            {
                "type": "Feature",
                "geometry": geom,
                "properties": props,
            }
        )

    fc = {
        "type": "FeatureCollection",
        "features": features,
    }
    path.write_text(json.dumps(fc, ensure_ascii=False, indent=2), encoding="utf-8")


def save_bundle(rows: List[Dict[str, Any]], out_dir: Path, stem: str) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    write_json(rows, out_dir / f"{stem}.json")
    write_csv(rows, out_dir / f"{stem}.csv")
    write_geojson(rows, out_dir / f"{stem}.geojson")


def group_by_key(rows: List[Dict[str, Any]], key: str) -> Dict[str, List[Dict[str, Any]]]:
    grouped: Dict[str, List[Dict[str, Any]]] = {}
    for row in rows:
        val = sanitize_component(str(row.get(key, "UNKNOWN")))
        grouped.setdefault(val, []).append(row)
    return grouped


def sort_rows(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    def _key(r: Dict[str, Any]) -> tuple:
        return (
            str(r.get("platform", "")),
            str(r.get("mode", "")),
            str(r.get("relative_orbit", "")),
            str(r.get("orbit_direction", "")),
            str(r.get("start_time_from_name", "")),
            str(r.get("product_name", "")),
        )

    return sorted(rows, key=_key)


def save_partitioned(rows: List[Dict[str, Any]], root_dir: Path) -> None:
    rows = sort_rows(rows)

    # 1) master
    save_bundle(rows, root_dir / "master", "all_products")

    # 2) platform
    by_platform = group_by_key(rows, "platform")
    for platform, platform_rows in by_platform.items():
        save_bundle(platform_rows, root_dir / platform / "all", "products")

        # 3) mode
        by_mode = group_by_key(platform_rows, "mode")
        for mode, mode_rows in by_mode.items():
            save_bundle(mode_rows, root_dir / platform / mode / "all", "products")

            # 4) relative orbit
            by_rel = group_by_key(mode_rows, "relative_orbit")
            for rel, rel_rows in by_rel.items():
                save_bundle(rel_rows, root_dir / platform / mode / rel, "products")

            # 5) direction
            by_dir = group_by_key(mode_rows, "orbit_direction")
            for d, d_rows in by_dir.items():
                save_bundle(mode_rows if False else d_rows, root_dir / platform / mode / f"DIR_{d}", "products")


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Partition Sentinel-1 OData/STAC JSON results into platform/mode/orbit folders."
    )
    parser.add_argument(
        "input_json",
        type=str,
        help="Path to OData/STAC result JSON file",
    )
    parser.add_argument(
        "--outdir",
        type=str,
        default="output_partitioned",
        help="Output root directory",
    )
    args = parser.parse_args()

    input_json = Path(args.input_json)
    outdir = Path(args.outdir)

    rows = load_rows(input_json)
    print(f"[INFO] loaded rows: {len(rows)} from {input_json}")

    enriched = enrich_rows(rows)
    print("[INFO] partition keys summary:")

    platforms = sorted({r.get("platform", "UNKNOWN") for r in enriched})
    modes = sorted({r.get("mode", "UNKNOWN") for r in enriched})
    rels = sorted({r.get("relative_orbit", "UNKNOWN") for r in enriched})
    dirs = sorted({r.get("orbit_direction", "UNKNOWN") for r in enriched})

    print(f"  platforms      : {platforms}")
    print(f"  modes          : {modes}")
    print(f"  relative_orbit : {rels[:10]}{' ...' if len(rels) > 10 else ''}")
    print(f"  orbit_direction: {dirs}")

    save_partitioned(enriched, outdir)
    print(f"[DONE] saved to: {outdir}")


if __name__ == "__main__":
    main()