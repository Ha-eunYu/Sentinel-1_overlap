"""Sentinel-1 제품 일괄 검색 — Copernicus STAC API.

제품 ID 목록 파일(TXT/CSV)을 읽어 STAC 카탈로그에서 각 제품을 찾고
JSON / CSV / GeoJSON 3종 파일로 저장한다.

기동 시 컬렉션 후보들의 존재 여부와 queryables(필터 가능 속성 스키마)를
확인해 두고, 검색 시 이를 힌트로 활용한다 — 검색 전략과 queryables
규약의 상세는 stac_client 모듈 docstring 참고.

사용법:
    python STAC_search.py                        # ./product_ids.txt 사용
    python STAC_search.py --input ids.txt --outdir results/

관련 모듈:
    stac_client — STAC API 호출, 2단계 검색 전략, 응답 -> 행 변환
    s1_io       — 제품 ID 목록 읽기
"""
from __future__ import annotations

import argparse
import csv
import json
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from s1_cli import add_search_io_args
from s1_io import read_product_ids, write_json
from stac_client import (
    S1_COLLECTION_CANDIDATES,
    check_collection_exists,
    find_product_stac,
    get_queryables,
    summarize_item,
)

DEFAULT_INPUT = "product_ids.txt"
DEFAULT_OUT_DIR = Path("stac_product_locations")


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Search Sentinel-1 products on the Copernicus STAC API."
    )
    add_search_io_args(parser, DEFAULT_INPUT, DEFAULT_OUT_DIR)
    return parser.parse_args()


def write_outputs(rows: List[Dict[str, Any]], out_dir: Path) -> None:
    """검색 결과를 3종 파일로 저장한다.

    - .json    : 전체 행 (지오메트리 포함, 후속 처리용 원본)
    - .csv     : 고정 컬럼 요약 (스프레드시트 열람용, 좌표는 소수점 6자리)
    - .geojson : 발견된 제품의 촬영 footprint (QGIS 등 지도 도구용)
    """
    out_dir.mkdir(parents=True, exist_ok=True)

    json_path = out_dir / "stac_product_locations.json"
    csv_path = out_dir / "stac_product_locations.csv"
    geojson_path = out_dir / "stac_product_locations.geojson"

    write_json(rows, json_path)

    header = ["product_name", "found", "collection_id", "item_id", "datetime", "center_lon", "center_lat"]
    with open(csv_path, "w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(header)
        for r in rows:
            writer.writerow([
                r["product_name"] or "",
                r["found"],
                r["collection_id"] or "",
                r["item_id"] or "",
                r["datetime"] or "",
                "" if r["center_lon"] is None else f"{r['center_lon']:.6f}",
                "" if r["center_lat"] is None else f"{r['center_lat']:.6f}",
            ])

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
    geojson_path.write_text(
        json.dumps({"type": "FeatureCollection", "features": features}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )


def main() -> None:
    args = parse_args()
    products = read_product_ids(args.input)
    print(f"[INFO] input products: {len(products)}")

    valid_collections: List[str] = []
    # 컬렉션별 queryables 조회 결과. 값의 의미:
    #   dict = 조회 성공(스키마 확인됨) -> 등재된 속성만 필터 시도
    #   None = 조회 실패(스키마 불명)   -> 모든 후보 속성 시도
    # (상세 규약은 stac_client.find_product_stac docstring 참고)
    queryables_map: Dict[str, Optional[Dict[str, Any]]] = {}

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
                props = sorted((queryables_map[cid].get("properties") or {}).keys())
                print(f"  - {cid}: OK (queryable properties: {props})")
            except Exception as e:
                queryables_map[cid] = None
                print(f"  - {cid}: OK (queryables lookup failed, will try all filters: {e})")
        else:
            print(f"  - {cid}: not found")

    rows = []
    for i, name in enumerate(products, start=1):
        print(f"[{i}/{len(products)}] STAC search: {name}")
        collection_id, item = find_product_stac(name, valid_collections, queryables_map)
        rows.append(summarize_item(name, collection_id, item))
        # 카탈로그 서버 배려용 소폭 지연 (rate limit 회피).
        time.sleep(0.05)

    out_dir = args.outdir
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
