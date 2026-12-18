"""시드 데이터. 점포·상호·좌표는 모두 시연용 가상 값이다."""
from __future__ import annotations

import csv
import random
from datetime import datetime, time
from pathlib import Path

from sqlmodel import Session, SQLModel, select

from app.models import Event, Setting, Store, User
from app.public import on as public_on
from app import payback as pb

EVENT = dict(
    name="서울라이트 DDP",
    venue="DDP(동대문디자인플라자)",
    lat=37.5671,
    lng=127.0095,
    qr_code="SISO-DDP-SEOULLIGHT",
    radius_m=1000,
)

# 시연용 팜플렛(서울_야간행사_3종) 가상 행사. QR에는 코드 글자(EVENT_0x)만 들어 있다.
# 좌표는 가안: 01은 가상 제휴점이 모인 DDP 서쪽, 02는 여의도 한강공원, 03은 경복궁.
DEMO_EVENTS = {
    "EVENT_01": dict(name="야간경제 해커톤 박람회", en="SEOUL NIGHT ECONOMY", venue="서울 도심 전시장",
                     tagline="도시의 밤을 바꾸는 아이디어와 기술", lat=37.5668, lng=127.0050,
                     program=[("18:00", "박람회 오픈"), ("19:00", "프로젝트 쇼케이스"), ("20:00", "AI·ICT 체험")]),
    "EVENT_02": dict(name="서울한강 불꽃놀이", en="SEOUL HAN RIVER FIREWORKS", venue="한강공원 일대",
                     tagline="한강의 밤하늘을 수놓는 빛의 축제", lat=37.5284, lng=126.9327,
                     program=[("19:00", "한강 야간마켓"), ("20:00", "라이브 스테이지"), ("20:30", "불꽃 연출")]),
    "EVENT_03": dict(name="야간 경복궁 축제", en="NIGHT GYEONGBOKGUNG", venue="경복궁 일대",
                     tagline="달빛 아래 만나는 궁궐의 아름다움", lat=37.5796, lng=126.9770,
                     program=[("18:30", "야간 궁궐 산책"), ("19:30", "전통음악 공연"), ("20:30", "빛의 포토존")]),
}


def ensure_demo_events(session: Session) -> None:
    """팜플렛 행사 3개가 DB에 없으면 넣는다(기존 시연 DB에도 서버를 켤 때 더해진다)."""
    have = {e.qr_code for e in session.exec(select(Event)).all()}
    added = False
    for code, d in DEMO_EVENTS.items():
        if code not in have:
            session.add(Event(name=d["name"], venue=d["venue"], lat=d["lat"], lng=d["lng"], qr_code=code,
                              end_at=default_event_end(), radius_m=1000, demo=True))
            added = True
    if added:
        session.commit()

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

# 공개 시연용 이름: 번호 없이 자연스럽게. 모두 지어낸 가상 상호(실제 가게와 무관).
PUBLIC_NAMES = {
    "골목포차 1": "을지 골목포차", "을지 호프 2": "을지 노가리호프", "시장전집 3": "광장 빈대떡집",
    "시장국수 4": "광장 잔치국수", "종로 야식 5": "종로 심야식당", "종로 막걸리 6": "종로 막걸리집",
    "창신 골목카페 7": "창신 언덕카페", "창신 포차 8": "창신 실내포차", "신당 곱창 9": "신당 연탄곱창",
    "신당 야장 10": "신당 야장포차", "황학 분식 11": "황학 떡볶이", "황학 와인바 12": "황학 와인바",
    "광희 카페 13": "광희 별빛카페", "광희 골목주점 14": "광희 이자카야", "흥인 야식 15": "흥인 순댓국",
}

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
        ensure_demo_events(session)
        return
    # 이용자는 시드하지 않는다. 처음 접속한 기기마다 새 이용자가 만들어진다.
    session.add(Event(end_at=default_event_end(), **EVENT))
    session.flush()  # 대표 행사(DDP)가 id 1이 되도록 먼저 넣는다
    rng = random.Random(42)
    areas = load_areas()
    for (name, alley, cat, lat, lng, seats, fr, tier, o_res, o_crew, o_rev, res, vac) in STORES:
        if public_on():
            name = PUBLIC_NAMES.get(name, name)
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
            promo_bp=pb.PROMO_MAX_BP if name in ("시장전집 3", "광장 빈대떡집") else 0,  # 예시 점포: 가게 선택 +1%p
        ))
    for k, v in DEFAULT_SETTINGS.items():
        session.add(Setting(key=k, value=v))
    session.commit()
    ensure_demo_events(session)


def reset(engine) -> None:
    """시연 모드: 모든 데이터를 지우고 시드를 다시 넣는다."""
    SQLModel.metadata.drop_all(engine)
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        seed(session)
