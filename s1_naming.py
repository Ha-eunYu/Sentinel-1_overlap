"""Sentinel-1 제품명(product name) 파싱 및 메타데이터 정규화 헬퍼.

Sentinel-1 제품명은 아래와 같은 고정 규칙의 언더스코어 구분 문자열이다.

    S1A_IW_SLC__1SDV_20250108T092325_20250108T092355_057351_070ED6_4709
    [0]  [1] [2] [3] [4]  [5]             [6]             [7]    [8]    [9]
    S1A: 플랫폼(위성)            IW: 촬영 모드           SLC: 제품 타입
    "" : (SLC 뒤 언더스코어 2개로 인한 빈 토큰)
    1SDV: 처리레벨(1)+클래스(S)+해상도(D)+편파(V)
    start / end: 촬영 시작·종료 시각 (UTC, %Y%m%dT%H%M%S)
    057351: 절대 궤도 번호        070ED6: mission data take ID
    4709: 제품 고유 ID(체크섬성 4자리)

여기 있는 함수들은 OData/STAC 응답처럼 "필드 이름이 소스마다 제각각인" 행(dict)을
플랫폼/모드/궤도 등 일관된 키로 정규화할 때 쓰인다. (partition_s1_results.py가 주 사용처)
"""
from __future__ import annotations

import re
from typing import Any, Dict, Iterable, Optional


def ensure_safe_suffix(name: str) -> str:
    """제품명 끝에 ``.SAFE`` 확장자가 없으면 붙여준다.

    Copernicus OData 카탈로그의 ``Name`` 필드는 항상 ``.SAFE`` 포함 형태이므로
    검색 전에 이 함수로 통일해야 exact match가 성립한다.
    """
    return name if name.endswith(".SAFE") else f"{name}.SAFE"


def strip_safe_suffix(name: str) -> str:
    """제품명 끝의 ``.SAFE`` 확장자를 제거한다. (ensure_safe_suffix의 역연산)"""
    return name[:-5] if name.endswith(".SAFE") else name


def normalize_product_name(row: Dict[str, Any]) -> Optional[str]:
    """행(dict)에서 제품명을 찾아 ``.SAFE`` 없는 표준형으로 돌려준다.

    OData 결과는 product_name/Name, STAC 결과는 id/item_id 처럼
    소스마다 제품명이 담긴 키가 달라, 알려진 후보 키를 순서대로 살핀다.
    "S1"으로 시작하는 첫 문자열만 제품명으로 인정한다
    (UUID 등 다른 식별자가 섞여 들어오는 것을 방지).
    """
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
    """제품명을 토큰으로 분해해 플랫폼/모드/궤도 등 메타데이터 dict로 반환한다.

    이름 규칙에 맞지 않는(토큰 10개 미만) 입력이면 모든 값이 None인
    dict를 돌려준다 — 호출부는 None 여부만 보고 폴백 처리하면 된다.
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

    # SLC 뒤 언더스코어가 2개라 split 결과에 빈 토큰([3])이 하나 끼는 것이
    # 정상이며, 그래서 유효한 이름은 토큰이 정확히 10개다.
    if len(parts) >= 10:
        result["platform"] = parts[0]
        result["mode"] = parts[1]
        result["product_type"] = parts[2]

        pol = parts[4]
        result["polarisation"] = pol

        # "1SDV" -> 1(레벨) / S(클래스) / D(해상도) / V(편파 첫 글자)
        if len(pol) >= 4:
            result["processing_level"] = pol[0]
            result["product_class"] = pol[1]
            result["resolution_class"] = pol[2]

        result["start_time_from_name"] = parts[5]
        result["end_time_from_name"] = parts[6]
        result["absolute_orbit"] = parts[7]
        result["mission_data_take_id"] = parts[8]
        result["product_unique_id"] = parts[9]

    return result


def sanitize_component(value: Optional[str]) -> str:
    """폴더명으로 안전하게 쓸 수 있도록 값을 정제한다.

    영숫자/언더스코어/하이픈 외의 문자는 모두 ``_``로 치환하고,
    비어 있으면 "UNKNOWN"을 돌려준다. 파티션 출력 경로
    (예: ``S1A/IW/R058/``)를 만들 때 경로 주입·특수문자 문제를 막는다.
    """
    if value is None:
        return "UNKNOWN"
    text = str(value).strip()
    if not text:
        return "UNKNOWN"
    text = re.sub(r"[^A-Za-z0-9_\-]+", "_", text)
    return text or "UNKNOWN"


def first_non_empty(row: Dict[str, Any], keys: Iterable[str]) -> Optional[Any]:
    """후보 키들을 순서대로 확인해 처음으로 '비어있지 않은' 값을 돌려준다.

    None과 공백 문자열은 건너뛴다. 소스(OData/STAC)마다 같은 의미의 값이
    다른 키에 들어있는 상황을 흡수하기 위한 헬퍼.
    """
    for k in keys:
        v = row.get(k)
        if v is None:
            continue
        if isinstance(v, str) and not v.strip():
            continue
        return v
    return None


def normalize_direction(value: Optional[Any]) -> str:
    """궤도 방향 표기를 ASCENDING/DESCENDING으로 통일한다.

    소스에 따라 "ASC", "A", "ascending" 등 제각각으로 오는 값을 흡수한다.
    매핑에 없는 미지의 값은 버리지 않고 sanitize해서 그대로 보존한다
    (데이터 손실보다 낯선 폴더명이 낫다).
    """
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
    """상대 궤도 번호를 ``R058`` 형태(3자리 0패딩)로 통일한다.

    "58", "R58", "r058" 등 어떤 표기로 와도 같은 폴더로 모이게 하기 위함.
    숫자로 해석할 수 없는 값은 sanitize해서 그대로 보존한다.
    """
    if value is None:
        return "UNKNOWN"

    text = str(value).strip()
    if not text:
        return "UNKNOWN"

    if text.isdigit():
        return f"R{int(text):03d}"

    m = re.fullmatch(r"[Rr]?(\d+)", text)
    if m:
        return f"R{int(m.group(1)):03d}"

    return sanitize_component(text)
