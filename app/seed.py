"""시드 데이터. 점포·상호·좌표는 모두 시연용 가상 값이다."""
from __future__ import annotations

import csv
import random
from datetime import datetime, time
from pathlib import Path

from sqlmodel import Session, SQLModel, select

from app.models import Event, Setting, Store, User

EVENT = dict(
    name="서울라이트 DDP",
    venue="DDP(동대문디자인플라자)",
    lat=37.5671,
    lng=127.0095,
    qr_code="SISO-DDP-SEOULLIGHT",
    radius_m=1000,
)

# 점포당 연 야간 매출(원): 기획안 3-1 그래프 값 기반 예시.
# 상위 상권 약 1억 3,887만, 중간 약 1억 1,149만, 하위 골목·시장 약 6,159만 원.
# 매출 원자료가 이 노트북에 없어 그래프 값 근처에서 점포마다 조금씩 다르게 만든다. 분기 값 = 연 ÷ 4.
ANNUAL_NIGHT_SALES = {"top": 138_870_000, "mid": 111_490_000, "low": 61_590_000}

# (이름, 골목, 업종, 위도, 경도, 좌석, 프랜차이즈, 매출 구간, 예약 가산, 크루 가산, 리뷰 가산, 오늘 예약 건수 또는 None, 빈자리)
STORES = [
    ("골목포차 1", "을지로4가", "주점", 37.5662, 126.9998, 24, False, "mid", True, True, False, None, "많음"),
    ("을지 호프 2", "을지로4가", "주점", 37.5669, 127.0003, 40, True, "top", False, True, False, None, "없음"),
    ("시장전집 3", "광장시장", "음식점", 37.5699, 127.0001, 30, False, "mid", False, True, True, None, "보통"),
    ("시장국수 4", "광장시장", "음식점", 37.5696, 127.0010, 18, False, "low", False, False, True, None, "많음"),
    ("종로 야식 5", "종로5가", "음식점", 37.5708, 127.0022, 28, True, "top", True, False, False, 20, "없음"),
    ("종로 막걸리 6", "종로5가", "주점", 37.5713, 127.0030, 20, False, "low", True, True, True, 2, "많음"),
    ("창신 골목카페 7", "창신", "카페", 37.5742, 127.0105, 16, False, "low", False, False, True, None, "많음"),
    ("창신 포차 8", "창신", "주점", 37.5738, 127.0122, 22, False, "low", False, True, False, None, "보통"),
    ("신당 곱창 9", "신당", "음식점", 37.5658, 127.0170, 36, False, "mid", True, True, True, 9, "보통"),
    ("신당 야장 10", "신당", "주점", 37.5650, 127.0160, 26, True, "top", True, False, False, 18, "없음"),
    ("황학 분식 11", "황학", "음식점", 37.5683, 127.0185, 14, False, "low", False, False, False, None, "많음"),
    ("황학 와인바 12", "황학", "주점", 37.5676, 127.0195, 18, False, "mid", True, False, True, 4, "보통"),
    ("광희 카페 13", "광희동", "카페", 37.5652, 127.0083, 30, True, "top", False, False, True, None, "보통"),
    ("광희 골목주점 14", "광희동", "주점", 37.5641, 127.0070, 20, False, "mid", False, True, False, None, "보통"),
    ("흥인 야식 15", "동대문", "음식점", 37.5710, 127.0093, 24, False, "low", True, True, False, 3, "많음"),
]

DEFAULT_SETTINGS = {
    "congestion_mock": "보통",
    "daily_budget": "300000",  # 하루 가산 예산(시소), 가안
}

DEMO_USER_NAME = "데모 이용자"


AREA_CSV = Path(__file__).resolve().parent.parent / "data" / "derived" / "area_scores_2025.csv"
# 기획안도 점포당 비교에서 뺀 이상치(점포당 매출이 비정상적으로 작음)
AREA_SKIP = ("창신역 1번", "동대문종합시장")


def load_areas() -> list[dict]:
    """scripts/build_area_scores.py가 만든 23개 상권 점포당 분기 야간 매출. 없으면 빈 목록."""
    if not AREA_CSV.exists():
        return []
    with open(AREA_CSV, encoding="utf-8-sig", newline="") as f:
        rows = [r for r in csv.DictReader(f) if r.get("lat") and r.get("per_store_quarterly")]
    return [dict(name=r["name"], lat=float(r["lat"]), lng=float(r["lng"]), q=int(float(r["per_store_quarterly"])))
            for r in rows if not any(s in r["name"] for s in AREA_SKIP)]


def nearest_area(lat: float, lng: float, areas: list[dict]) -> dict | None:
    from app.payback import haversine_m
    return min(areas, key=lambda a: haversine_m(lat, lng, a["lat"], a["lng"]), default=None)


def default_event_end() -> datetime:
    return datetime.combine(datetime.now().date(), time(21, 0))


def seed(session: Session) -> None:
    if session.exec(select(Event)).first():
        return
    # 이용자는 시드하지 않는다. 처음 접속한 기기마다 새 이용자가 만들어진다.
    session.add(Event(end_at=default_event_end(), **EVENT))
    rng = random.Random(42)
    areas = load_areas()
    for (name, alley, cat, lat, lng, seats, fr, tier, o_res, o_crew, o_rev, res, vac) in STORES:
        area = nearest_area(lat, lng, areas)
        if area:
            # 가장 가까운 상권의 2025년 점포당 분기 야간 매출(상권분석서비스 원자료로 계산)
            quarterly, area_name = area["q"], area["name"]
            source = "서울시 상권분석서비스 2025 추정매출·점포(가까운 상권 값)"
        else:
            annual = int(ANNUAL_NIGHT_SALES[tier] * (1 + rng.uniform(-0.08, 0.08)))
            quarterly, area_name, source = annual // 4, None, "기획안 3-1 그래프 값 기반 예시"
        session.add(Store(
            name=name, alley=alley, category=cat, lat=lat, lng=lng, seats=seats, is_franchise=fr,
            quarterly_night_sales=quarterly, sales_area=area_name, sales_source=source,
            reservations=res, vacancy=vac,
            opt_reservation=o_res, opt_crew=o_crew, opt_review=o_rev,
        ))
    for k, v in DEFAULT_SETTINGS.items():
        session.add(Setting(key=k, value=v))
    session.commit()


def reset(engine) -> None:
    """시연 모드: 모든 데이터를 지우고 시드를 다시 넣는다."""
    SQLModel.metadata.drop_all(engine)
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        seed(session)
