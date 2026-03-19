import requests

name = "S1A_IW_SLC__1SDV_20250108T092325_20250108T092355_057351_070ED6_4709.SAFE"
url = (
    "https://catalogue.dataspace.copernicus.eu/odata/v1/Products"
    f"?$filter=Name eq '{name}'"
)

r = requests.get(url, timeout=60)
r.raise_for_status()
print(r.json())