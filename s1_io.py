"""파일 입출력 공용 헬퍼 (제품 ID 목록 읽기, JSON/CSV/GeoJSON 쓰기).

출력 3형제(write_json / write_csv / write_geojson)는 partition_s1_results.py의
"행(dict) 리스트를 여러 포맷으로 동시 저장" 요구에서 나온 범용 구현이다.
컬럼 구성이 고정된 검색 스크립트(Obata_search.py 등)는 자체 포맷터를 유지한다.
"""
from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any, Dict, List

from s1_geometry import get_geometry


# ---------------------------------------------------------------------------
# 입력
# ---------------------------------------------------------------------------

def read_product_ids(path: Path) -> List[str]:
    """제품 ID 목록을 TXT 또는 CSV 파일에서 읽는다.

    - ``.txt``: 한 줄에 하나씩. 빈 줄은 무시.
    - ``.csv``: ``product_id`` 컬럼 필수. 컬럼이 없으면 어떤 컬럼이
      있었는지 알려주는 ValueError를 던진다 (원인 파악용).

    Raises:
        FileNotFoundError: 경로가 파일이 아닐 때.
        ValueError: 지원하지 않는 확장자거나 CSV에 product_id 컬럼이 없을 때.
    """
    if not path.is_file():
        raise FileNotFoundError(path)

    if path.suffix.lower() == ".txt":
        with open(path, "r", encoding="utf-8") as f:
            return [line.strip() for line in f if line.strip()]

    if path.suffix.lower() == ".csv":
        ids: List[str] = []
        with open(path, newline="", encoding="utf-8") as f:
            reader = csv.DictReader(f)
            if reader.fieldnames is None or "product_id" not in reader.fieldnames:
                raise ValueError(
                    f"{path}: expected a 'product_id' column, found {reader.fieldnames}"
                )
            for row in reader:
                ids.append(row["product_id"].strip())
        return ids

    raise ValueError(f"{path}: only .txt or .csv supported")


def load_rows(json_path: Path) -> List[Dict[str, Any]]:
    """검색 결과 JSON을 행(dict) 리스트로 읽는다.

    두 가지 구조를 지원한다:
    - 행 리스트(list of dict): 검색 스크립트의 기본 출력 형식.
    - GeoJSON FeatureCollection: properties를 행으로 펼치고
      geometry를 ``geometry`` 키로 붙인다.

    dict가 아닌 원소는 조용히 걸러낸다 (부분 손상된 파일도 최대한 처리).
    """
    data = json.loads(json_path.read_text(encoding="utf-8"))

    if isinstance(data, list):
        return [x for x in data if isinstance(x, dict)]

    if isinstance(data, dict) and data.get("type") == "FeatureCollection":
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


# ---------------------------------------------------------------------------
# 출력
# ---------------------------------------------------------------------------

def write_json(rows: List[Dict[str, Any]], path: Path) -> None:
    """행 리스트를 사람이 읽을 수 있는 형태(들여쓰기, 비ASCII 유지)로 저장한다."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(rows, ensure_ascii=False, indent=2), encoding="utf-8")


def write_csv(rows: List[Dict[str, Any]], path: Path) -> None:
    """행 리스트를 CSV로 저장한다.

    행마다 키 구성이 다를 수 있으므로 전체 행의 키 합집합을
    (정렬해서) 헤더로 쓴다. dict/list 값은 JSON 문자열로 직렬화해
    한 셀에 담는다 — 지오메트리 좌표가 여기 해당한다.
    """
    path.parent.mkdir(parents=True, exist_ok=True)

    if not rows:
        path.write_text("", encoding="utf-8")
        return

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
    """행 리스트를 GeoJSON FeatureCollection으로 저장한다.

    지오메트리가 없는 행은 제외한다(GeoJSON Feature는 geometry 필수).
    지오메트리 계열 키(geometry/geofootprint/GeoFootprint)는 properties에서
    빼고, 남은 dict/list 값은 JSON 문자열로 직렬화한다
    (QGIS 등에서 속성 테이블로 열람 가능하게).
    """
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

        features.append({
            "type": "Feature",
            "geometry": geom,
            "properties": props,
        })

    fc = {"type": "FeatureCollection", "features": features}
    path.write_text(json.dumps(fc, ensure_ascii=False, indent=2), encoding="utf-8")


def save_bundle(rows: List[Dict[str, Any]], out_dir: Path, stem: str) -> None:
    """같은 행 리스트를 JSON + CSV + GeoJSON 세 포맷으로 한꺼번에 저장한다.

    파티션 출력의 기본 단위: ``{out_dir}/{stem}.json|.csv|.geojson``
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    write_json(rows, out_dir / f"{stem}.json")
    write_csv(rows, out_dir / f"{stem}.csv")
    write_geojson(rows, out_dir / f"{stem}.geojson")
