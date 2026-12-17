"""운영자 지도용 실시간 혼잡도: 서울 실시간 도시데이터(OA-21285) 장소 중 DDP 주변·도심 24곳.

장소 이름은 API에서 실제로 응답하는 것만 골랐다(2026-12-15 확인). 좌표는 장소 중심의 대략값.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from urllib.parse import quote

import httpx

from app.providers.seoul import LiveCache

PLACES = [
    ("DDP(동대문디자인플라자)", 37.5671, 127.0095), ("동대문 관광특구", 37.5705, 127.0080),
    ("동대문역", 37.5716, 127.0110), ("광장(전통)시장", 37.5701, 126.9996),
    ("종로·청계 관광특구", 37.5698, 126.9910), ("창덕궁·종묘", 37.5760, 126.9930),
    ("익선동", 37.5741, 126.9895), ("인사동", 37.5740, 126.9855), ("혜화역", 37.5822, 127.0019),
    ("북촌한옥마을", 37.5826, 126.9830), ("서촌", 37.5790, 126.9700), ("광화문광장", 37.5725, 126.9769),
    ("광화문·덕수궁", 37.5677, 126.9760), ("덕수궁길·정동길", 37.5658, 126.9740),
    ("북창동 먹자골목", 37.5625, 126.9780), ("명동 관광특구", 37.5636, 126.9850),
    ("남대문시장", 37.5592, 126.9776), ("남산공원", 37.5512, 126.9882), ("서울역", 37.5547, 126.9707),
    ("왕십리역", 37.5612, 127.0371), ("청량리 제기동 일대 전통시장", 37.5806, 127.0395),
    ("서울숲공원", 37.5444, 127.0374), ("성수카페거리", 37.5445, 127.0560), ("이태원 관광특구", 37.5345, 126.9946),
]


def _one(key: str, name: str, lat: float, lng: float) -> dict | None:
    try:
        d = httpx.get(f"http://openapi.seoul.go.kr:8088/{key}/json/citydata_ppltn/1/5/{quote(name)}", timeout=10).json()
        row = d["SeoulRtd.citydata_ppltn"][0]
        return dict(name=name, lat=lat, lng=lng, level=row.get("AREA_CONGEST_LVL"),
                    min=int(float(row.get("AREA_PPLTN_MIN") or 0)), max=int(float(row.get("AREA_PPLTN_MAX") or 0)),
                    time=row.get("PPLTN_TIME"), msg=row.get("AREA_CONGEST_MSG", "")[:120])
    except Exception:
        return None


def fetch_places(key: str) -> list[dict]:
    with ThreadPoolExecutor(8) as ex:
        rows = list(ex.map(lambda p: _one(key, *p), PLACES))
    rows = [r for r in rows if r]
    if not rows:
        raise RuntimeError("실시간 도시데이터 응답 없음")
    return rows


places = LiveCache("혼잡도 24곳", 600, "SEOUL_API_KEY", fetch_places, "live_places")
