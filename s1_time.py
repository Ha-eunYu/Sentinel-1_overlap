"""Sentinel-1 장면(scene) 타임스탬프 파싱 헬퍼.

OData의 ContentDate(ISO 8601, 마이크로초 포함), STAC의 datetime,
제품명에서 뽑은 compact 형식(%Y%m%dT%H%M%S) 등 소스마다 다른
시각 표기를 하나의 datetime으로 흡수한다.
"""
from __future__ import annotations

from datetime import datetime
from typing import Dict, Optional

# 시도 순서대로 나열한 지원 포맷. 앞의 두 개는 ISO 8601 변형,
# 마지막은 제품명에 박힌 compact 표기다.
_DATETIME_FORMATS = [
    "%Y-%m-%dT%H:%M:%S.%f",  # 예: 2025-01-08T09:23:25.767368
    "%Y-%m-%dT%H:%M:%S",     # 예: 2025-01-08T09:23:25
    "%Y%m%dT%H%M%S",         # 예: 20250108T092325 (제품명 유래)
]


def parse_datetime_safe(value: Optional[str]) -> Optional[datetime]:
    """문자열을 datetime으로 파싱하되, 어떤 실패도 None으로 흡수한다.

    배치 분석 도중 시각 하나가 깨져 있다고 전체를 중단하지 않기 위한 규약.
    UTC 지시자 "Z"는 잘라내고 naive datetime으로 다룬다
    (이 저장소의 모든 시각이 UTC라 tz 정보를 유지할 필요가 없다).
    """
    if not value:
        return None

    text = value.strip()
    if not text:
        return None

    if text.endswith("Z"):
        text = text[:-1]

    for fmt in _DATETIME_FORMATS:
        try:
            return datetime.strptime(text, fmt)
        except ValueError:
            pass

    return None


def get_scene_datetime(row: Dict) -> Optional[datetime]:
    """행(dict)에서 장면 촬영 시각을 찾아 돌려준다.

    신뢰도 순서로 후보 키를 확인한다:
    1. content_start — OData ContentDate.Start (가장 정확)
    2. datetime      — STAC properties.datetime
    3. start_time_from_name — 제품명에서 파싱한 시작 시각 (초 단위 정밀도)
    """
    candidates = [
        row.get("content_start"),
        row.get("datetime"),
        row.get("start_time_from_name"),
    ]
    for c in candidates:
        dt = parse_datetime_safe(c)
        if dt is not None:
            return dt
    return None
