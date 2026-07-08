# Sentinel-1 overlap

51개 댐에 대한 Sentinel-1 위성 촬영 범위 확인

## 설치

```bash
pip install -r requirements.txt
```

## 파이프라인

1. **검색** — 제품 ID 목록(TXT/CSV)으로 Copernicus 카탈로그를 조회해
   위치·시각 메타데이터를 얻는다. OData/STAC 둘 중 하나(또는 둘 다) 사용.

   ```bash
   python Obata_search.py --input product_ids.txt --outdir odata_product_locations
   python STAC_search.py  --input product_ids.txt --outdir stac_product_locations
   ```

   `--input`을 생략하면 현재 디렉토리의 `product_ids.txt`를 사용한다.
   TXT는 한 줄에 제품 ID 하나, CSV는 `product_id` 컬럼이 필요하다.

2. **파티셔닝** — 검색 결과 JSON을 플랫폼/모드/궤도별 폴더로 정리한다.

   ```bash
   python partition_s1_results.py stac_product_locations/stac_product_locations.json \
       --outdir output_partitioned_stac
   ```

3. **중첩 분석** — 댐 AOI(KML 폴더)와 Sentinel-1 촬영 범위(`master/all_products.json`)의
   중첩을 계산해 CSV 3종(summary/detail/stats)으로 저장한다.

   ```bash
   python count_dam_s1_overlaps.py \
       --products-json output_partitioned_stac/master/all_products.json \
       --kml-dir dam_AOI/ \
       --outdir dam_overlap_results
   ```

   `--products-json`, `--kml-dir`는 필수 인자다(환경마다 데이터 위치가 다르므로
   기본값을 두지 않았다). 존재하지 않는 경로를 넘기면 즉시 에러로 종료한다.

## 모듈 구성

- `Obata_search.py` / `STAC_search.py` / `count_dam_s1_overlaps.py` / `partition_s1_results.py`
  — 실행 진입점. 각각 `argparse`로 입출력 경로를 받는다.
- `odata_client.py` / `stac_client.py` — Copernicus OData/STAC API 클라이언트.
- `s1_geometry.py` — GeoJSON 중심점, KML 파싱(다중 Placemark union 포함).
- `s1_naming.py` — Sentinel-1 제품명 파싱, 궤도/방향 표기 정규화.
- `s1_time.py` — 장면 촬영 시각 파싱.
- `s1_io.py` — 제품 ID 목록 읽기, JSON/CSV/GeoJSON 저장.
- `s1_cli.py` — argparse용 경로 검증 헬퍼(`existing_file`/`existing_dir`).
- `Obata.py` — OData 단건 조회 스크래치 스크립트 (디버깅용, 파이프라인에 속하지 않음).
