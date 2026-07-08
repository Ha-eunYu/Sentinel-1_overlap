"""댐 AOI(KML) × Sentinel-1 촬영 범위 중첩 분석.

검색 스크립트가 만든 제품 목록 JSON(지오메트리 포함)과 댐 AOI KML
디렉토리를 입력받아, 댐마다 어떤 장면(scene)이 몇 번 겹치는지 계산해
CSV 3종으로 저장한다.

- summary : 댐 1행 요약 + 처리 상태(OK / ERROR: ...)
- stats   : summary에서 status 컬럼만 뺀 통계 전용 버전
- detail  : (댐, 장면) 조합 1행씩 — 겹친 장면의 전체 메타데이터

성능: 장면 지오메트리로 STRtree 공간 인덱스를 한 번 만들어두고,
댐마다 bounding box가 겹치는 후보만 추린 뒤 정밀 intersects 검사를
수행한다. 전수 비교(댐 수 × 장면 수) 대비 장면이 많아질수록 유리하다.
STRtree.query()가 정수 인덱스를 돌려주는 shapely 2.x API를 전제한다
(requirements.txt에서 shapely>=2.0 고정).

사용법:
    python count_dam_s1_overlaps.py \
        --products-json output_partitioned_stac/master/all_products.json \
        --kml-dir dam_AOI/ \
        [--outdir dam_overlap_results]

관련 모듈:
    s1_geometry — KML 파싱(다중 Placemark union 포함)
    s1_time     — 장면 촬영 시각 파싱
"""
from __future__ import annotations

import argparse
import csv
import json
from collections import Counter
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Tuple

from shapely.geometry import shape
from shapely.geometry.base import BaseGeometry
from shapely.strtree import STRtree

from s1_cli import existing_dir, existing_file
from s1_geometry import read_kml_polygon
from s1_time import get_scene_datetime

DEFAULT_OUT_DIR = Path("dam_overlap_results")

# CSV 컬럼 정의. summary = stats + status.
STATS_FIELDS = [
    "kml_file",
    "dam_name",
    "overlap_count",
    "first_scene",
    "last_scene",
    "s1a_count",
    "s1c_count",
    "iw_count",
    "ew_count",
]
SUMMARY_FIELDS = STATS_FIELDS + ["status"]
DETAIL_FIELDS = [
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
]


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Count Sentinel-1 scene / dam AOI (KML) overlaps."
    )
    # 입력 두 개는 필수 — 기본값을 두지 않아, 안 넘기면 argparse가
    # "required" 에러로 즉시 알려준다. 경로 존재 검증은 type 콜백이 수행.
    parser.add_argument("--products-json", type=existing_file, required=True,
                         help="Sentinel-1 scene 목록 JSON 경로 (partition_s1_results.py의 all_products.json)")
    parser.add_argument("--kml-dir", type=existing_dir, required=True,
                         help="댐 AOI KML 파일들이 있는 디렉토리")
    parser.add_argument("--outdir", type=Path, default=DEFAULT_OUT_DIR,
                         help=f"결과 CSV를 저장할 디렉토리 (기본값: ./{DEFAULT_OUT_DIR})")
    return parser.parse_args()


def load_products(json_path: Path) -> List[Dict]:
    """제품 목록 JSON을 읽고, 지오메트리(dict)가 있는 행만 남긴다.

    지오메트리 없는 행(검색 미발견 등)은 중첩 판정이 불가능하므로
    조용히 제외한다 — 제외 규모는 main()의 INFO 로그로 확인 가능.
    """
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
    """None을 빈 문자열로 바꿔 CSV 셀에 "None"이 찍히는 것을 막는다."""
    return "" if value is None else str(value)


def write_csv_rows(path: Path, fieldnames: List[str], rows: List[Dict]) -> None:
    """행 리스트를 지정 컬럼 순서의 CSV로 저장한다.

    인코딩은 utf-8-sig(BOM 포함) — 한국어 Windows Excel에서 바로 열어도
    한글이 깨지지 않게 하기 위함이다.
    """
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        writer = csv.DictWriter(f, fieldnames=fieldnames)
        writer.writeheader()
        writer.writerows(rows)


def main() -> None:
    args = parse_args()
    out_dir: Path = args.outdir
    summary_csv = out_dir / "dam_s1_overlap_summary.csv"
    detail_csv = out_dir / "dam_s1_overlap_detail.csv"
    stats_csv = out_dir / "dam_s1_overlap_stats.csv"

    out_dir.mkdir(parents=True, exist_ok=True)

    # --- 1) 장면 목록 로드 + 지오메트리 파싱 --------------------------------
    products = load_products(args.products_json)
    product_geoms: List[Tuple[Dict, BaseGeometry]] = []

    for r in products:
        try:
            geom = shape(r["geometry"])
            product_geoms.append((r, geom))
        except Exception:
            # 깨진 지오메트리 하나가 분석 전체를 막지 않게 건너뛴다.
            continue

    print(f"[INFO] Product rows with geometry: {len(product_geoms)}")

    # --- 2) 공간 인덱스 구축 (전체 실행에서 딱 한 번) -----------------------
    scene_geoms = [geom for _, geom in product_geoms]
    scene_tree = STRtree(scene_geoms) if scene_geoms else None

    summary_rows: List[Dict] = []
    detail_rows: List[Dict] = []
    stats_rows: List[Dict] = []

    kml_files = sorted(args.kml_dir.glob("*.kml"))
    print(f"[INFO] KML files found: {len(kml_files)}")

    # --- 3) 댐별 중첩 판정 ---------------------------------------------------
    for idx, kml_path in enumerate(kml_files, start=1):
        print(f"[{idx}/{len(kml_files)}] Processing: {kml_path.name}")

        try:
            dam_name, dam_poly = read_kml_polygon(kml_path)
        except Exception as e:
            # KML 하나가 깨져 있어도 나머지 댐 분석은 계속한다.
            # 실패한 댐은 summary에 상태만 기록해 눈에 띄게 남긴다.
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
                "status": f"ERROR: {e}",
            })
            continue

        matched_rows: List[Dict] = []
        matched_datetimes: List[datetime] = []
        platform_counter: Counter = Counter()
        mode_counter: Counter = Counter()

        # 공간 인덱스로 bounding box 겹침 후보를 추린 뒤(query),
        # 후보에 대해서만 정밀 교차 검사(intersects)를 수행한다.
        candidate_indices = scene_tree.query(dam_poly) if scene_tree is not None else []
        for i in candidate_indices:
            row, scene_geom = product_geoms[i]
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

        # detail은 시각 오름차순으로 정렬해 보기 좋게 저장한다.
        # 시각이 없는 행은 datetime.max로 취급해 맨 뒤로 보낸다.
        matched_rows_sorted = sorted(
            matched_rows,
            key=lambda r: (
                get_scene_datetime(r) or datetime.max,
                safe_str(r.get("product_name")),
            ),
        )

        first_scene = min(matched_datetimes).isoformat() if matched_datetimes else ""
        last_scene = max(matched_datetimes).isoformat() if matched_datetimes else ""

        stats_row = {
            "kml_file": kml_path.name,
            "dam_name": dam_name,
            "overlap_count": len(matched_rows),
            "first_scene": first_scene,
            "last_scene": last_scene,
            "s1a_count": platform_counter.get("S1A", 0),
            "s1c_count": platform_counter.get("S1C", 0),
            "iw_count": mode_counter.get("IW", 0),
            "ew_count": mode_counter.get("EW", 0),
        }
        stats_rows.append(stats_row)
        summary_rows.append({**stats_row, "status": "OK"})

        for row in matched_rows_sorted:
            detail_rows.append({
                "kml_file": kml_path.name,
                "dam_name": dam_name,
                **{k: safe_str(row.get(k)) for k in DETAIL_FIELDS[2:]},
            })

    # --- 4) 결과 저장 --------------------------------------------------------
    write_csv_rows(summary_csv, SUMMARY_FIELDS, summary_rows)
    write_csv_rows(detail_csv, DETAIL_FIELDS, detail_rows)
    write_csv_rows(stats_csv, STATS_FIELDS, stats_rows)

    print()
    print(f"[DONE] Summary CSV : {summary_csv}")
    print(f"[DONE] Detail CSV  : {detail_csv}")
    print(f"[DONE] Stats CSV   : {stats_csv}")
    print(f"[INFO] Dam count   : {len(summary_rows)}")
    print(f"[INFO] Detail rows : {len(detail_rows)}")


if __name__ == "__main__":
    main()
