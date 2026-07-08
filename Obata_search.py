"""Sentinel-1 제품 일괄 검색 — Copernicus OData API.

제품 ID 목록 파일(TXT/CSV)을 읽어 제품별 위치·시각 메타데이터를 조회하고
JSON / CSV / GeoJSON / 미발견 목록 4종 파일로 저장한다.

사용법:
    python Obata_search.py                       # ./product_ids.txt 사용
    python Obata_search.py --input ids.txt --outdir results/

관련 모듈:
    odata_client — OData API 호출과 응답 -> 행 변환
    s1_io        — 제품 ID 목록 읽기
"""
from __future__ import annotations

import argparse
import csv
import json
import time
from pathlib import Path
from typing import Any, Dict, List

from odata_client import query_odata_exact, summarize_product
from s1_cli import add_search_io_args
from s1_io import read_product_ids, write_json

DEFAULT_INPUT = "product_ids.txt"
DEFAULT_OUT_DIR = Path("odata_product_locations")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Search Sentinel-1 products on the Copernicus OData API."
    )
    add_search_io_args(parser, DEFAULT_INPUT, DEFAULT_OUT_DIR)
    return parser.parse_args()


def write_outputs(rows: List[Dict[str, Any]], out_dir: Path) -> None:
    """검색 결과를 4종 파일로 저장한다.

    - .json    : 전체 행 (지오메트리 포함, 후속 처리용 원본)
    - .csv     : 고정 컬럼 요약 (스프레드시트 열람용, 좌표는 소수점 6자리)
    - .geojson : 발견된 제품의 촬영 footprint (QGIS 등 지도 도구용)
    - odata_not_found.txt : 미발견 제품명 목록 (재시도/원인 조사용)
    """
    out_dir.mkdir(parents=True, exist_ok=True)

    json_path = out_dir / "odata_product_locations.json"
    csv_path = out_dir / "odata_product_locations.csv"
    geojson_path = out_dir / "odata_product_locations.geojson"
    missing_path = out_dir / "odata_not_found.txt"

    write_json(rows, json_path)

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

    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(header)
        for r in rows:
            writer.writerow([
                r["product_name"] or "",
                r["product_name_safe"] or "",
                r["found"],
                r["odata_id"] or "",
                r["content_start"] or "",
                r["content_end"] or "",
                "" if r["center_lon"] is None else f"{r['center_lon']:.6f}",
                "" if r["center_lat"] is None else f"{r['center_lat']:.6f}",
                r["s3_path"] or "",
                r["footprint_wkt"] or "",
            ])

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
    args = parse_args()
    products = read_product_ids(args.input)
    print(f"[INFO] input products: {len(products)}")

    rows: List[Dict[str, Any]] = []
    for i, name in enumerate(products, start=1):
        print(f"[{i}/{len(products)}] OData search: {name}")
        try:
            item = query_odata_exact(name)
        except Exception as e:
            # 한 제품의 네트워크 오류가 배치 전체를 멈추지 않게 격리하고,
            # 해당 제품은 미발견(found=False)으로 기록해 나중에 재시도할 수 있게 한다.
            print(f"  [ERROR] {name}: {e}")
            item = None

        rows.append(summarize_product(name, item))
        # 카탈로그 서버 배려용 소폭 지연 (rate limit 회피).
        time.sleep(0.05)

    out_dir = args.outdir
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
