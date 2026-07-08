"""명령행 인자(argparse) 공용 헬퍼.

각 진입점 스크립트(Obata_search.py, STAC_search.py, count_dam_s1_overlaps.py)가
"경로 인자를 받되, 존재하지 않으면 즉시 명확한 에러로 종료"하는 패턴을 반복하므로
argparse의 ``type=`` 콜백 형태로 한곳에 모았다.

``type=`` 콜백을 쓰면:
- 인자 파싱 시점에 바로 검증되므로, 스크립트 본문 깊숙한 곳에서
  FileNotFoundError 스택트레이스가 터지는 대신 argparse 표준 사용법 에러
  (usage 출력 + exit code 2)로 실패한다.
- 기본값을 문자열로 지정하면 기본값에도 동일한 검증이 적용된다.
  (argparse는 문자열 기본값에 한해 type 콜백을 통과시킨다)
"""
from __future__ import annotations

import argparse
from pathlib import Path


def existing_file(value: str) -> Path:
    """인자로 받은 경로가 실제 존재하는 '파일'인지 검증하고 Path로 변환한다.

    존재하지 않거나 디렉토리인 경우 argparse.ArgumentTypeError를 던져
    argparse가 "error: argument --xxx: ..." 형식으로 출력하고 종료하게 한다.
    """
    p = Path(value)
    if not p.is_file():
        raise argparse.ArgumentTypeError(f"파일이 존재하지 않습니다: {value}")
    return p


def existing_dir(value: str) -> Path:
    """인자로 받은 경로가 실제 존재하는 '디렉토리'인지 검증하고 Path로 변환한다."""
    p = Path(value)
    if not p.is_dir():
        raise argparse.ArgumentTypeError(f"디렉토리가 존재하지 않습니다: {value}")
    return p


def add_search_io_args(
    parser: argparse.ArgumentParser,
    default_input: str,
    default_outdir: Path,
) -> None:
    """제품 검색 스크립트(Obata_search.py, STAC_search.py) 공용 --input/--outdir 인자.

    두 스크립트가 "제품 ID 목록 파일을 읽어 결과 디렉토리에 저장한다"는
    동일한 입출력 형태를 갖고 있어 argparse 설정을 여기 하나로 모았다.
    """
    parser.add_argument("--input", type=existing_file, default=default_input,
                         help=f"제품 ID 목록 TXT/CSV 경로 (기본값: {default_input})")
    parser.add_argument("--outdir", type=Path, default=default_outdir,
                         help=f"결과를 저장할 디렉토리 (기본값: {default_outdir})")
