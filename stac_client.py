"""Copernicus Data Space STAC API 클라이언트.

제품명으로 STAC 아이템을 찾는 2단계 검색 전략을 구현한다:

1. **직접 조회** (``exact_item_try``): ``/collections/{cid}/items/{id}``
   GET — STAC 아이템 id가 제품명과 같은 경우 요청 1~2번으로 끝나는
   가장 싼 경로. 실측상 대부분 여기서 해결된다.
2. **필터 검색 폴백** (``filter_try``): 직접 조회가 실패하면 제품명이
   들어있을 법한 속성(title 등)을 CQL2 필터로 검색한다.
   이때 컬렉션의 queryables 스키마를 힌트로 활용해 지원이 확인된
   속성만 시도한다 — 자세한 규약은 find_product_stac 참고.

API 문서: https://documentation.dataspace.copernicus.eu/APIs/STAC.html
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

import requests

from s1_geometry import geometry_center
from s1_naming import ensure_safe_suffix

STAC_ROOT = "https://stac.dataspace.copernicus.eu/v1"

# 요청 타임아웃(초).
TIMEOUT = 60

# 검색 대상 컬렉션 후보. 실제 배포 ID는 환경에 따라 달라질 수 있어
# 후보를 여럿 두고 기동 시 존재 여부를 확인해 걸러 쓴다.
S1_COLLECTION_CANDIDATES = [
    "sentinel-1-slc",
    "sentinel-1-slc-iw",
    "sentinel-1-slc-wv",
    "sentinel-1-grd",  # SLC 제품이 잘못 배치됐는지 확인용
]

# 필터 검색에서 제품명을 대조할 속성 후보.
# "id"는 여기 넣지 않는다 — exact_item_try의 GET이 이미 id exact match를
# 수행하므로, 필터로 다시 물으면 성공 가능성 없이 요청만 늘어난다.
FILTER_PROPERTY_CANDIDATES = [
    "title",
    "s3:product_path",
    "product:name",
    "product:id",
]


def stac_get(url: str) -> Optional[Dict[str, Any]]:
    """GET 요청을 보내고 JSON을 돌려준다. 404는 None으로 정규화한다.

    404를 예외가 아닌 None으로 다루는 이유: "없음"은 이 클라이언트에서
    정상 흐름(다음 후보 시도)이기 때문이다. 그 외 4xx/5xx는 예외로 전파한다.
    """
    r = requests.get(url, timeout=TIMEOUT)
    if r.status_code == 404:
        return None
    r.raise_for_status()
    return r.json()


def check_collection_exists(collection_id: str) -> bool:
    """컬렉션이 이 STAC 배포에 존재하는지 확인한다."""
    data = stac_get(f"{STAC_ROOT}/collections/{collection_id}")
    return data is not None


def get_queryables(collection_id: str) -> Dict[str, Any]:
    """컬렉션의 queryables(필터 가능한 속성 스키마)를 가져온다.

    Returns:
        queryables JSON dict. 404면 빈 dict.
        (호출부는 "조회 실패"를 예외로 구분하므로 여기서 삼키지 않는다)
    """
    data = stac_get(f"{STAC_ROOT}/collections/{collection_id}/queryables")
    return data or {}


def post_search(filter_obj: Dict[str, Any]) -> List[Dict[str, Any]]:
    """CQL2-JSON 필터로 ``/search``에 POST 검색을 수행한다."""
    payload = {
        "filter-lang": "cql2-json",
        "filter": filter_obj,
        # exact match 목적이므로 소량이면 충분하다.
        "limit": 5,
    }
    r = requests.post(f"{STAC_ROOT}/search", json=payload, timeout=TIMEOUT)
    r.raise_for_status()
    return r.json().get("features", [])


def exact_item_try(collection_id: str, product_name: str) -> Optional[Dict[str, Any]]:
    """아이템 id 직접 조회. 제품명 원형과 ``.SAFE`` 부착형 둘 다 시도한다."""
    for candidate in [product_name, ensure_safe_suffix(product_name)]:
        item = stac_get(f"{STAC_ROOT}/collections/{collection_id}/items/{candidate}")
        if item is not None:
            return item
    return None


def filter_try(collection_id: str, property_name: str, value: str) -> List[Dict[str, Any]]:
    """지정 속성 == 값 조건으로 컬렉션 한정 필터 검색을 수행한다."""
    return post_search({
        "op": "and",
        "args": [
            {"op": "=", "args": [{"property": "collection"}, collection_id]},
            {"op": "=", "args": [{"property": property_name}, value]},
        ],
    })


def find_product_stac(
    product_name: str,
    valid_collections: List[str],
    queryables_map: Dict[str, Optional[Dict[str, Any]]],
) -> Tuple[Optional[str], Optional[Dict[str, Any]]]:
    """제품명으로 STAC 아이템을 찾는다. (모듈 docstring의 2단계 전략)

    Args:
        product_name: ``.SAFE`` 유무 무관한 Sentinel-1 제품명.
        valid_collections: 존재가 확인된 컬렉션 ID 목록 (검색 순서 유지).
        queryables_map: 컬렉션별 queryables 조회 결과.
            **값의 의미가 셋으로 나뉜다:**
            - dict: 조회 성공(스키마 확인됨). 스키마에 등재된 속성만 필터 시도.
            - None: 조회 자체가 실패(스키마 불명). 모든 후보 속성을 시도.
              — 과거에 "조회 실패 = 필터 검색 전면 차단"으로 처리해
              제품을 통째로 놓치던 버그가 있었다. 실패와 미지원을
              구분하는 이 규약이 그 버그의 수정이다.
            - 키 없음: None과 동일하게 취급 (.get()이 None을 주므로).

    Returns:
        (collection_id, item) — 발견 시. 모두 실패하면 (None, None).
    """
    for collection_id in valid_collections:
        # 1단계: id 직접 조회 (가장 싸고 대부분 여기서 끝난다).
        item = exact_item_try(collection_id, product_name)
        if item:
            return collection_id, item

        # 2단계: 필터 검색 폴백.
        values_to_try = [product_name, ensure_safe_suffix(product_name)]

        q = queryables_map.get(collection_id)
        if q is not None:
            # 스키마가 확인됐으면 등재된 속성만 시도해 불필요한 요청을 줄인다.
            known_props = set((q.get("properties") or {}).keys())
            props_to_try = [p for p in FILTER_PROPERTY_CANDIDATES if p in known_props]
        else:
            # 스키마 불명이면 보수적으로 전부 시도한다 (누락 방지 우선).
            props_to_try = FILTER_PROPERTY_CANDIDATES

        for prop in props_to_try:
            for v in values_to_try:
                try:
                    feats = filter_try(collection_id, prop, v)
                except Exception as e:
                    # 한 속성의 실패가 나머지 시도를 막지 않도록 격리하되,
                    # 진단 가능하게 경고는 남긴다.
                    print(f"  [WARN] filter_try({collection_id}, {prop}={v!r}) failed: {e}")
                    feats = []
                if feats:
                    return collection_id, feats[0]

    return None, None


def summarize_item(
    product_name: str,
    collection_id: Optional[str],
    item: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    """STAC 아이템을 이 저장소의 표준 행(dict) 스키마로 변환한다.

    item이 None(미발견)이어도 같은 키 구성의 행을 돌려준다 —
    출력 CSV/JSON에서 발견/미발견 행의 컬럼이 어긋나지 않게 하기 위함.
    """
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
