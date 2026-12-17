"""원자료(data/raw)에서 화면용 정적 레이어를 만든다(data/derived, 커밋 대상).

- night_spots.json : 서울시 야경명소 정보(OA-22579) 51곳
- events_seoul.json: 서울시 문화행사 정보(OA-15486) 중 좌표가 있고 기준일 이후 끝나는 행사
- areas_seoul.geojson: 상권 영역(OA-15560, TM→WGS84) + 2025 점포당 야간 매출(서울 전체 상권)

실행: .venv\\Scripts\\python.exe scripts\\build_static_layers.py
"""
from __future__ import annotations

import csv
import json
import re
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RAW = ROOT / "data" / "raw"
OUT = ROOT / "data" / "derived"
BASE_DAY = "2026-12-15"  # 원자료를 내려받은 날


def _latlng(a: str, b: str):
    """(위도, 경도) 순서를 바로잡는다. 원자료에 두 값이 뒤바뀐 행이 있다."""
    try:
        x, y = float(a), float(b)
    except ValueError:
        return None
    for lat, lng in ((x, y), (y, x)):
        if 37.3 <= lat <= 37.8 and 126.7 <= lng <= 127.3:
            return round(lat, 6), round(lng, 6)
    return None


def _text(s: str, n: int = 140) -> str:
    s = re.sub(r"<[^>]+>", " ", s or "")
    s = re.sub(r"&[a-z]+;", " ", s)
    s = re.sub(r"\s+", " ", s).strip()
    return s if len(s) <= n else s[:n].rstrip() + "…"


def build_spots() -> int:
    src = RAW / "OA-22579" / "서울시 야경명소 정보.csv"
    rows = list(csv.DictReader(src.open(encoding="cp949", errors="replace")))
    spots = []
    for r in rows:
        ll = _latlng(r["위도"], r["경도"])
        if not ll:
            continue
        spots.append(dict(id=int(r["번호"]), name=r["장소명"].strip(), kind=r["분류"].strip(),
                          addr=r["주소"].strip(), lat=ll[0], lng=ll[1], hours=_text(r["운영시간"], 60),
                          free=r["유무료구분"].strip(), desc=_text(r["내용"]), subway=_text(r["지하철"], 60)))
    spots.sort(key=lambda s: s["id"])
    (OUT / "night_spots.json").write_text(json.dumps(dict(source="서울시 야경명소 정보(OA-22579), 2026-12-15 내려받음",
                                                          spots=spots), ensure_ascii=False, indent=1), encoding="utf-8")
    return len(spots)


def build_events() -> int:
    src = RAW / "OA-15486" / "서울시 문화행사 정보.csv"
    out = []
    with src.open(encoding="cp949", errors="replace") as f:
        for r in csv.DictReader(f):
            end = (r.get("종료일") or "")[:10]
            if end < BASE_DAY:
                continue
            ll = _latlng(r.get("위도(Y좌표)", ""), r.get("경도(X좌표)", ""))
            if not ll:
                continue
            out.append(dict(title=_text(r.get("공연/행사명", ""), 80), kind=r.get("분류", ""), gu=r.get("자치구", ""),
                            place=_text(r.get("장소", ""), 50), start=(r.get("시작일") or "")[:10], end=end,
                            free=r.get("유무료", ""), lat=ll[0], lng=ll[1],
                            link=r.get("문화포털상세URL") or r.get("홈페이지?주소", "")))
    out.sort(key=lambda e: (e["start"], e["end"]))
    (OUT / "events_seoul.json").write_text(json.dumps(dict(source="서울시 문화행사 정보(OA-15486), 2026-12-15 내려받음",
                                                           base_day=BASE_DAY, events=out), ensure_ascii=False),
                                           encoding="utf-8")
    return len(out)


if __name__ == "__main__":
    OUT.mkdir(parents=True, exist_ok=True)
    what = sys.argv[1:] or ["spots", "events", "areas"]
    if "spots" in what:
        print("야경명소", build_spots(), "곳")
    if "events" in what:
        print("문화행사(좌표 있음, 기준일 이후 종료)", build_events(), "건")
    if "areas" in what:
        try:
            from build_area_layer import build_areas  # 3단계(운영자 지도)에서 추가
        except ImportError:
            print("상권 레이어: 아직 없음")
        else:
            print("상권", build_areas(), "곳")
