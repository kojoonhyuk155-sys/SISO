"""실시간 혼잡도 provider.

.env에 SEOUL_API_KEY가 있으면 서울 실시간 도시데이터(OA-21285)의 장소 인구 API에서
DDP 혼잡도(AREA_CONGEST_LVL)를 가져온다. 키가 없거나 호출이 실패하면 대시보드에서 고른 모의 값을 쓴다.
"""
from __future__ import annotations

import os
import time
from urllib.parse import quote

import httpx

from app.payback import CONGESTION_LEVELS

CACHE_SECONDS = 300
_cache: dict = {"at": 0.0, "level": None, "min": None, "max": None, "time": None}


def _int(v):
    try:
        return int(float(v))
    except (TypeError, ValueError):
        return None


def last_population() -> dict:
    """마지막으로 받은 DDP 인구 범위(없으면 빈 값)."""
    return dict(min=_cache["min"], max=_cache["max"], time=_cache["time"])


def get_congestion(mock_level: str) -> tuple[str, str]:
    """반환: (혼잡도 단계, 출처 설명)."""
    key = os.getenv("SEOUL_API_KEY", "").strip()
    if not key:
        return mock_level, "모의 값(운영 보조에서 선택)"
    if _cache["level"] and time.time() - _cache["at"] < CACHE_SECONDS:
        return _cache["level"], "서울 실시간 도시데이터"
    place = os.getenv("SEOUL_CITYDATA_PLACE", "DDP(동대문디자인플라자)")
    url = f"http://openapi.seoul.go.kr:8088/{key}/json/citydata_ppltn/1/5/{quote(place)}"
    try:
        data = httpx.get(url, timeout=3).json()
        row = data["SeoulRtd.citydata_ppltn"][0]
        level = row["AREA_CONGEST_LVL"]
        if level in CONGESTION_LEVELS:
            _cache.update(at=time.time(), level=level, min=_int(row.get("AREA_PPLTN_MIN")),
                          max=_int(row.get("AREA_PPLTN_MAX")), time=row.get("PPLTN_TIME"))
            return level, "서울 실시간 도시데이터"
    except Exception:  # 네트워크·키·응답 형식 오류는 모의 값으로 대체
        pass
    return mock_level, "모의 값(실시간 API 호출 실패)"
