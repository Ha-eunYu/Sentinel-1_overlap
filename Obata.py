"""OData API 단건 조회 예제 (개발/디버깅용 스크래치).

제품 하나를 하드코딩해 원본 OData 응답 JSON을 그대로 출력한다.
API 응답 구조를 눈으로 확인하고 싶을 때 쓴다.
일괄 검색은 Obata_search.py를 사용할 것.
"""
import requests

name = "S1A_IW_SLC__1SDV_20250108T092325_20250108T092355_057351_070ED6_4709.SAFE"
url = (
    "https://catalogue.dataspace.copernicus.eu/odata/v1/Products"
    f"?$filter=Name eq '{name}'"
)

r = requests.get(url, timeout=60)
r.raise_for_status()
print(r.json())
