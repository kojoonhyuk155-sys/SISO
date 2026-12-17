"""인증키가 필요한 서울 실시간 API 수집 스크립트.

.env에 키를 넣으면 동작한다(키 값은 출력하지 않는다).
  SEOUL_API_KEY         서울 열린데이터광장 일반 인증키: 실시간 도시데이터, 따릉이, 문화행사
  SEOUL_SUBWAY_API_KEY  실시간 지하철 인증키(별도 발급): 지하철 실시간 도착정보
결과는 data/realtime/<이름>_<시각>.json 에 저장한다(커밋하지 않음).

사용법: python scripts/fetch_realtime.py [citydata] [bike] [events] [subway]   (인자 없으면 전부)
"""
from __future__ import annotations

import json
import math
import os
import sys
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

import httpx
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "data" / "realtime"
load_dotenv(ROOT / ".env")

DDP = (37.5671, 127.0095)
PLACE = os.getenv("SEOUL_CITYDATA_PLACE", "DDP(동대문디자인플라자)")
SUBWAY_STATION = "동대문역사문화공원"
BIKE_RADIUS_M = 1000


def _dist(lat, lng):
    r = 6_371_000
    p1, p2 = math.radians(DDP[0]), math.radians(lat)
    a = (math.sin((p2 - p1) / 2) ** 2
         + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lng - DDP[1]) / 2) ** 2)
    return 2 * r * math.asin(math.sqrt(a))


def _save(name: str, data) -> Path:
    OUT.mkdir(parents=True, exist_ok=True)
    p = OUT / f"{name}_{datetime.now():%Y%m%d_%H%M%S}.json"
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return p


def _get(url: str):
    r = httpx.get(url, timeout=15)
    r.raise_for_status()
    return r.json()


def citydata(key: str) -> str:
    """실시간 도시데이터(OA-21285): DDP 혼잡도·인구·주변 정보 전체."""
    data = _get(f"http://openapi.seoul.go.kr:8088/{key}/json/citydata/1/5/{quote(PLACE)}")
    p = _save("citydata_ddp", data)
    try:
        lvl = data["CITYDATA"]["LIVE_PPLTN_STTS"][0]["AREA_CONGEST_LVL"]
    except (KeyError, IndexError, TypeError):
        lvl = "(응답에서 혼잡도를 찾지 못함)"
    return f"DDP 혼잡도: {lvl} → {p.name}"


def bike(key: str) -> str:
    """따릉이 실시간 대여정보(OA-15493): DDP 반경 1km 대여소만 추림."""
    rows = []
    for start in range(1, 4001, 1000):
        try:
            data = _get(f"http://openapi.seoul.go.kr:8088/{key}/json/bikeList/{start}/{start + 999}/")
        except httpx.HTTPError:
            break
        part = data.get("rentBikeStatus", {}).get("row", [])
        rows += part
        if len(part) < 1000:
            break
    near = [r | {"dist_m": round(_dist(float(r["stationLatitude"]), float(r["stationLongitude"])))}
            for r in rows if r.get("stationLatitude")
            and _dist(float(r["stationLatitude"]), float(r["stationLongitude"])) <= BIKE_RADIUS_M]
    near.sort(key=lambda r: r["dist_m"])
    p = _save("bike_ddp_1km", near)
    return f"따릉이 대여소 {len(near)}곳(전체 {len(rows)}곳 중) → {p.name}"


def events(key: str) -> str:
    """문화행사 정보(OA-15486) API: DDP에서 열리는 행사만 추림."""
    rows, total, start = [], None, 1
    while total is None or start <= total:  # 한 번에 최대 1,000건, 전체 건수만큼 반복
        try:
            data = _get(f"http://openapi.seoul.go.kr:8088/{key}/json/culturalEventInfo/{start}/{start + 999}/")
        except httpx.HTTPError:
            break
        info = data.get("culturalEventInfo", {})
        total = int(info.get("list_total_count", 0))
        part = info.get("row", [])
        if not part:
            break
        rows += part
        start += 1000
    today = datetime.now().strftime("%Y-%m-%d")
    ddp = [r for r in rows if any(k in (r.get("PLACE", "") + r.get("TITLE", ""))
                                  for k in ("DDP", "동대문디자인플라자"))]
    current = [r for r in ddp if r.get("END_DATE", "")[:10] >= today]
    _save("events_ddp_all", ddp)
    p = _save("events_ddp", current)
    return f"DDP 문화행사 진행·예정 {len(current)}건(DDP 전체 {len(ddp)}건, 서울 전체 {len(rows)}건 중) → {p.name}"


def subway(key: str) -> str:
    """지하철 실시간 도착정보(OA-12764): 동대문역사문화공원역."""
    data = _get(f"http://swopenAPI.seoul.go.kr/api/subway/{key}/json/realtimeStationArrival/0/20/"
                f"{quote(SUBWAY_STATION)}")
    p = _save("subway_ddp", data)
    n = len(data.get("realtimeArrivalList", []) or [])
    return f"{SUBWAY_STATION}역 도착정보 {n}건 → {p.name}"


JOBS = {"citydata": ("SEOUL_API_KEY", citydata), "bike": ("SEOUL_API_KEY", bike),
        "events": ("SEOUL_API_KEY", events), "subway": ("SEOUL_SUBWAY_API_KEY", subway)}


def main() -> None:
    names = sys.argv[1:] or list(JOBS)
    for name in names:
        env, fn = JOBS[name]
        key = os.getenv(env, "").strip()
        if not key:
            print(f"[{name}] 건너뜀: .env에 {env}가 없어요.")
            continue
        try:
            print(f"[{name}] {fn(key)}")
        except Exception as e:  # 키 값이 섞일 수 있는 URL은 출력하지 않는다
            print(f"[{name}] 실패: {type(e).__name__}")


if __name__ == "__main__":
    main()
