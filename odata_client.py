"""Copernicus Data Space OData API 클라이언트.

제품명 exact match 검색만 담당하는 얇은 래퍼다.
API 문서: https://documentation.dataspace.copernicus.eu/APIs/OData.html
인증 없이 카탈로그 검색이 가능하다 (다운로드에만 토큰 필요).
"""
from __future__ import annotations

from typing import Any, Dict, Optional

import requests

from s1_geometry import geometry_center
from s1_naming import ensure_safe_suffix

ODATA_URL = "https://catalogue.dataspace.copernicus.eu/odata/v1/Products"

# 요청 타임아웃(초). 카탈로그가 느릴 때가 있어 넉넉히 잡았다.
TIMEOUT = 60


def escape_odata_literal(value: str) -> str:
    """OData 문자열 리터럴용 이스케이프.

    OData 규격에서 문자열 리터럴 안의 작은따옴표는 두 번 반복해
    표현한다 (``O'Brien`` -> ``O''Brien``). 제품명에 따옴표가 들어올
    일은 없지만, 입력이 파일에서 오므로 쿼리 구문 깨짐을 방어한다.
    """
    return value.replace("'", "''")


def build_filter(product_name_safe: str) -> str:
    """제품명 exact match용 ``$filter`` 식을 만든다.

    ``Collection/Name eq 'SENTINEL-1'`` 조건을 함께 걸면 서버가
    Sentinel-1 파티션만 뒤지므로 응답이 눈에 띄게 빨라진다.
    """
    safe_name = escape_odata_literal(product_name_safe)
    return f"Collection/Name eq 'SENTINEL-1' and Name eq '{safe_name}'"


def query_odata_exact(product_name: str) -> Optional[Dict[str, Any]]:
    """제품명으로 OData 카탈로그를 exact match 검색한다.

    입력 제품명에 ``.SAFE``가 없으면 붙여서 검색한다
    (카탈로그의 Name 필드는 항상 .SAFE 포함).

    Returns:
        일치하는 제품의 OData 엔티티 dict, 없으면 None.

    Raises:
        requests.HTTPError 등: 네트워크/서버 오류는 그대로 전파한다.
            배치 처리에서의 오류 격리는 호출부 책임이다.
    """
    product_name_safe = ensure_safe_suffix(product_name)

    params = {
        "$filter": build_filter(product_name_safe),
        # exact match이므로 1건이 정상. 2로 잡은 것은 중복 등록 등
        # 이상 상황을 나중에 발견할 여지를 남기기 위함이다.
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
    """OData 응답 엔티티를 이 저장소의 표준 행(dict) 스키마로 변환한다.

    item이 None(미발견)이어도 같은 키 구성의 행을 돌려준다 —
    출력 CSV/JSON에서 발견/미발견 행의 컬럼이 어긋나지 않게 하기 위함.

    주요 필드:
    - geofootprint: GeoJSON 지오메트리 (OData의 GeoFootprint)
    - footprint_wkt: WKT 문자열 (OData의 Footprint, QGIS 참고용)
    - center_lon/center_lat: 촬영 범위 무게중심 (지도 라벨링용)
    """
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
