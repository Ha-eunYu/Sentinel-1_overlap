"""Sentinel-1 검색 결과를 플랫폼/모드/궤도별 폴더로 파티셔닝.

검색 스크립트(Obata_search.py / STAC_search.py)의 결과 JSON을 읽어
행마다 제품명 파싱·메타데이터 정규화를 수행한 뒤(enrich),
아래 계층 구조로 JSON + CSV + GeoJSON 묶음을 저장한다.

    {outdir}/
    ├── master/all_products.*            # 전체 (정렬된 원본)
    └── {platform}/                      # 예: S1A, S1C
        ├── all/products.*               # 플랫폼 전체
        └── {mode}/                      # 예: IW, EW
            ├── all/products.*           # 플랫폼+모드 전체
            ├── {relative_orbit}/        # 예: R058 (모르면 UNKNOWN)
            │   └── products.*
            └── DIR_{direction}/         # 예: DIR_ASCENDING
                └── products.*

사용법:
    python partition_s1_results.py 결과.json [--outdir output_partitioned]

관련 모듈:
    s1_naming   — 제품명 파싱, 궤도/방향 정규화
    s1_geometry — 행에서 지오메트리 추출
    s1_io       — JSON 로드, 3종 포맷 묶음 저장
"""
from __future__ import annotations

import argparse
from pathlib import Path
from typing import Any, Dict, List

from s1_cli import existing_file
from s1_geometry import get_geometry
from s1_io import load_rows, save_bundle
from s1_naming import (
    first_non_empty,
    normalize_direction,
    normalize_product_name,
    normalize_relative_orbit,
    parse_product_name,
    sanitize_component,
)

# 상대 궤도 번호가 담겨 있을 수 있는 키 후보 (소스별 표기 차이 흡수).
RELATIVE_ORBIT_KEYS = [
    "relative_orbit",
    "sat:relative_orbit",
    "sar:relative_orbit",
    "orbitnumber_rel",
    "relativeOrbitNumber",
    "relativeOrbitNumber_start",
    "relativeOrbitNumber_stop",
]

# 궤도 방향(상승/하강)이 담겨 있을 수 있는 키 후보.
ORBIT_DIRECTION_KEYS = [
    "orbit_direction",
    "sat:orbit_state",
    "orbitState",
    "orbitDirection",
    "pass_direction",
    "direction",
]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Partition Sentinel-1 OData/STAC JSON results into platform/mode/orbit folders."
    )
    parser.add_argument("input_json", type=existing_file,
                         help="OData/STAC 검색 결과 JSON 경로")
    parser.add_argument("--outdir", type=Path, default=Path("output_partitioned"),
                         help="출력 루트 디렉토리 (기본값: output_partitioned)")
    return parser.parse_args()


def enrich_row(row: Dict[str, Any]) -> Dict[str, Any]:
    """행 하나에 파티셔닝용 표준 키들을 채워 넣는다.

    처리 순서:
    1. 제품명을 찾아 표준형으로 통일 (product_name)
    2. 제품명에서 파싱한 메타데이터로 빈 필드를 보충
       (이미 값이 있는 필드는 덮어쓰지 않는다 — API가 준 값이 우선)
    3. 상대 궤도/궤도 방향을 후보 키들에서 찾아 정규화
    4. 지오메트리를 ``geometry`` 키로 표준화
    5. platform/mode가 끝내 비었으면 "UNKNOWN"으로 확정
       (파티션 폴더명이 비는 것을 방지)

    원본 row는 변경하지 않고 사본을 돌려준다.
    """
    out = dict(row)

    product_name = normalize_product_name(out)
    out["product_name"] = product_name

    parsed: Dict[str, Any] = {}
    if product_name:
        parsed = parse_product_name(product_name)

    # 이름에서 파싱한 값은 "빈 곳 채우기"로만 쓴다.
    for k, v in parsed.items():
        if out.get(k) in (None, ""):
            out[k] = v

    out["relative_orbit"] = normalize_relative_orbit(
        first_non_empty(out, RELATIVE_ORBIT_KEYS)
    )
    out["orbit_direction"] = normalize_direction(
        first_non_empty(out, ORBIT_DIRECTION_KEYS)
    )

    # 소스별 지오메트리 키(geofootprint/GeoFootprint/geometry)를
    # geometry 하나로 표준화한다.
    geom = get_geometry(out)
    if geom is not None:
        out["geometry"] = geom

    out["platform"] = sanitize_component(out.get("platform"))
    out["mode"] = sanitize_component(out.get("mode"))

    return out


def enrich_rows(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    return [enrich_row(r) for r in rows]


def group_by_key(rows: List[Dict[str, Any]], key: str) -> Dict[str, List[Dict[str, Any]]]:
    """행들을 지정 키 값으로 그룹핑한다. 키 값은 폴더명으로 쓰이므로 sanitize한다."""
    grouped: Dict[str, List[Dict[str, Any]]] = {}
    for row in rows:
        val = sanitize_component(str(row.get(key, "UNKNOWN")))
        grouped.setdefault(val, []).append(row)
    return grouped


def sort_rows(rows: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """플랫폼 > 모드 > 궤도 > 방향 > 시각 > 제품명 순의 안정 정렬.

    출력 파일을 diff/열람하기 좋게 결정적(deterministic) 순서로 만든다.
    """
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
    """모듈 docstring의 계층 구조대로 파티션 묶음들을 저장한다."""
    rows = sort_rows(rows)

    # 1) master — 전체
    save_bundle(rows, root_dir / "master", "all_products")

    # 2) 플랫폼별
    by_platform = group_by_key(rows, "platform")
    for platform, platform_rows in by_platform.items():
        save_bundle(platform_rows, root_dir / platform / "all", "products")

        # 3) 모드별
        by_mode = group_by_key(platform_rows, "mode")
        for mode, mode_rows in by_mode.items():
            save_bundle(mode_rows, root_dir / platform / mode / "all", "products")

            # 4) 상대 궤도별
            by_rel = group_by_key(mode_rows, "relative_orbit")
            for rel, rel_rows in by_rel.items():
                save_bundle(rel_rows, root_dir / platform / mode / rel, "products")

            # 5) 궤도 방향별 — 궤도 폴더와 이름 충돌을 피하려고 DIR_ 접두사를 붙인다.
            by_dir = group_by_key(mode_rows, "orbit_direction")
            for d, d_rows in by_dir.items():
                save_bundle(d_rows, root_dir / platform / mode / f"DIR_{d}", "products")


def main() -> None:
    args = parse_args()

    rows = load_rows(args.input_json)
    print(f"[INFO] loaded rows: {len(rows)} from {args.input_json}")

    enriched = enrich_rows(rows)

    # 파티션 키 분포를 미리 보여줘, 기대와 다른 결과(UNKNOWN 다수 등)를
    # 저장 전에 눈으로 확인할 수 있게 한다.
    print("[INFO] partition keys summary:")
    platforms = sorted({r.get("platform", "UNKNOWN") for r in enriched})
    modes = sorted({r.get("mode", "UNKNOWN") for r in enriched})
    rels = sorted({r.get("relative_orbit", "UNKNOWN") for r in enriched})
    dirs = sorted({r.get("orbit_direction", "UNKNOWN") for r in enriched})

    print(f"  platforms      : {platforms}")
    print(f"  modes          : {modes}")
    print(f"  relative_orbit : {rels[:10]}{' ...' if len(rels) > 10 else ''}")
    print(f"  orbit_direction: {dirs}")

    save_partitioned(enriched, args.outdir)
    print(f"[DONE] saved to: {args.outdir}")


if __name__ == "__main__":
    main()
