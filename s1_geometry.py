"""지오메트리 공용 헬퍼 (GeoJSON dict 중심, shapely 기반).

이 저장소의 데이터 흐름에서 지오메트리는 항상 GeoJSON 스타일 dict
(``{"type": "Polygon", "coordinates": [...]}``)로 주고받고,
실제 기하 연산이 필요한 순간에만 shapely 객체로 변환한다.
"""
from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

from shapely.geometry import Polygon, shape
from shapely.geometry.base import BaseGeometry
from shapely.ops import unary_union

# KML 문서의 XML 네임스페이스. ElementTree의 find/findall에 prefix로 쓰인다.
KML_NS = {"kml": "http://www.opengis.net/kml/2.2"}


def geometry_center(geom: Optional[Dict[str, Any]]) -> Tuple[Optional[float], Optional[float]]:
    """GeoJSON 지오메트리의 무게중심 (경도, 위도)를 돌려준다.

    shapely의 GEOS 기반 centroid를 사용하므로:
    - 구멍(hole)이 있는 Polygon도 정확히 반영된다.
    - MultiPolygon은 모든 파트를 고려한다 (첫 파트만 보지 않음).

    지오메트리가 없거나(None/빈 dict) 파싱 불가/빈 지오메트리면
    (None, None)을 돌려준다 — 출력 CSV에서 빈 칸으로 표시하기 위한 규약.
    """
    if not geom:
        return None, None

    try:
        centroid = shape(geom).centroid
    except Exception:
        # 좌표 누락, 잘못된 타입 등 어떤 형태로 깨져 있어도
        # 배치 전체를 멈추지 않고 "중심점 없음"으로 처리한다.
        return None, None

    if centroid.is_empty:
        return None, None

    return centroid.x, centroid.y


def get_geometry(row: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """행(dict)에서 지오메트리 dict를 찾아 돌려준다.

    소스별로 키가 다르다:
    - OData 검색 결과: ``geofootprint`` (원본 응답은 ``GeoFootprint``)
    - STAC 검색 결과: ``geometry``
    셋 중 처음 발견되는 dict를 반환하고, 없으면 None.
    """
    for key in ("geofootprint", "geometry", "GeoFootprint"):
        geom = row.get(key)
        if isinstance(geom, dict):
            return geom
    return None


def read_kml_polygon(kml_path: Path) -> Tuple[str, BaseGeometry]:
    """KML 파일에서 댐 AOI 폴리곤을 읽어 (이름, 지오메트리)로 돌려준다.

    KML 안의 **모든** Placemark / Polygon을 수집해 하나의
    (Multi)Polygon으로 합친다(unary_union). 댐 AOI가 여러 Placemark나
    다중 폴리곤으로 구성된 경우 첫 번째 것만 읽으면 나머지 영역이
    조용히 누락되어 중첩 카운트가 틀어지기 때문이다.

    이름은 처음 발견되는 비어있지 않은 ``<name>`` 요소를 쓰고,
    하나도 없으면 파일명(stem)으로 대체한다.

    Raises:
        ValueError: Placemark가 없거나, 유효한(꼭짓점 3개 이상) 폴리곤이
            하나도 없는 경우. 호출부(분석 스크립트)는 이를 잡아
            해당 댐을 상태 "ERROR: ..."로 기록하고 계속 진행한다.
    """
    root = ET.parse(kml_path).getroot()

    placemarks = root.findall(".//kml:Placemark", KML_NS)
    if not placemarks:
        raise ValueError("No Placemark found")

    dam_name: Optional[str] = None
    polygons: List[Polygon] = []

    for placemark in placemarks:
        if dam_name is None:
            name_el = placemark.find("kml:name", KML_NS)
            if name_el is not None and name_el.text and name_el.text.strip():
                dam_name = name_el.text.strip()

        # 한 Placemark 안에 Polygon이 여러 개(MultiGeometry 등)일 수 있어 findall 사용.
        for coords_el in placemark.findall(".//kml:Polygon//kml:coordinates", KML_NS):
            if not coords_el.text:
                continue

            # KML 좌표는 "lon,lat[,alt]" 토큰의 공백 구분 나열이다.
            coords: List[Tuple[float, float]] = []
            for token in coords_el.text.strip().split():
                parts = token.split(",")
                lon = float(parts[0])
                lat = float(parts[1])
                coords.append((lon, lat))

            # 꼭짓점 3개 미만이면 폴리곤이 성립하지 않으므로 건너뛴다.
            if len(coords) < 3:
                continue

            poly = Polygon(coords)
            if not poly.is_valid:
                # 자기교차 등 invalid 지오메트리는 buffer(0) 트릭으로 복구 시도.
                poly = poly.buffer(0)
            polygons.append(poly)

    if not polygons:
        raise ValueError("No Polygon coordinates found")

    if dam_name is None:
        dam_name = kml_path.stem

    # 폴리곤이 하나면 union이 불필요하므로 그대로 반환한다.
    dam_geom = polygons[0] if len(polygons) == 1 else unary_union(polygons)
    return dam_name, dam_geom
