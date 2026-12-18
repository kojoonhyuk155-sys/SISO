"""SISO 제휴 택시 호출(모의). 실제 택시 호출 API·배차·결제는 없다. 화면에 '모의 호출 · 실제 택시가 오지 않아요'.

시소 사용 규칙(사용자 요청 그대로):
- 서울 사업구역 택시: 시소 사용 가능
- 서울 밖 사업구역 택시(예: 경기): 출발지와 도착지가 모두 서울 안일 때만 시소 사용 가능
- 그 밖에는 시소 사용 불가 → 등록한 모의 카드로만

요금(가안, 서울 중형택시 기준): 기본 4,800원(1.6km), 이후 131m당 100원, 심야 22~04시 20% · 23~02시 40% 할증.
도로 거리 = 직선거리 × 1.3(가안). 시계외 할증은 넣지 않고 '실제 요금은 미터기 기준'으로 안내한다.
택시 결제에는 페이백이 없다(교통 사용처). 장부에는 교통 사용(모의) · 택시 로 남는다.
"""
from __future__ import annotations

import math
import random
from datetime import datetime

from sqlmodel import Session, select

from app import pay as sp
from app.models import Ledger, TaxiRide, User
from app.services import SisoError, log_step
from app.transit import MEMO_PREFIX

BASE_FARE, BASE_M, STEP_M, STEP_FARE = 4_800, 1_600, 131, 100
ROAD_FACTOR = 1.3
MAX_CALLS_PER_DAY = 10  # 공개 체험판 남용 방지(가안)
MOCK_NOTE = "모의 호출 · 실제 택시가 오지 않아요"

# 서울 경계 근사 다각형(가안, 꼭짓점 24개 · lat, lng). 행정 경계 자료가 저장소에 없어 손으로 잡은 값이다.
SEOUL = [
    (37.701, 127.015), (37.690, 127.095), (37.640, 127.115), (37.585, 127.115), (37.555, 127.110),
    (37.545, 127.145), (37.555, 127.183), (37.530, 127.180), (37.500, 127.145), (37.475, 127.140),
    (37.460, 127.125), (37.445, 127.075), (37.430, 127.050), (37.445, 127.000), (37.430, 126.985),
    (37.455, 126.930), (37.432, 126.905), (37.475, 126.855), (37.485, 126.820), (37.540, 126.795),
    (37.585, 126.795), (37.600, 126.900), (37.665, 126.940), (37.690, 127.000),
]

PLACES = [  # 도착지 추천(가안): 서울 안·밖을 섞어 규칙이 보이게
    ("서울역", 37.5547, 126.9707), ("홍대입구역", 37.5572, 126.9245), ("강남역", 37.4979, 127.0276),
    ("잠실역", 37.5133, 127.1001), ("여의도역", 37.5216, 126.9242), ("건대입구역", 37.5404, 127.0692),
    ("판교역(성남)", 37.3948, 127.1112), ("일산 정발산역(고양)", 37.6597, 126.7733),
    ("인천공항 제1터미널", 37.4491, 126.4510), ("수원역", 37.2659, 127.0000),
]
COMPANIES = {"서울": ["한빛운수(가상)", "새벽교통(가상)", "누리택시(가상)"], "경기": ["경기한결운수(가상)", "새솔교통(가상)"]}
REGIONS = ("서울", "경기")
STEPS = ["assigned", "arriving", "onboard", "arrived", "paid"]
STEP_LABELS = {"assigned": "배차 완료", "arriving": "도착 예정", "onboard": "운행 중", "arrived": "하차 · 결제 대기",
               "paid": "결제 완료", "cancelled": "취소"}


def in_seoul(lat: float, lng: float) -> bool:
    inside, ring = False, SEOUL
    for i in range(len(ring)):
        (y1, x1), (y2, x2) = ring[i], ring[i - 1]
        if (y1 > lat) != (y2 > lat) and lng < (x2 - x1) * (lat - y1) / (y2 - y1) + x1:
            inside = not inside
    return inside


def straight_m(a: tuple[float, float], b: tuple[float, float]) -> float:
    r = 6_371_000
    p1, p2 = math.radians(a[0]), math.radians(b[0])
    dp, dl = p2 - p1, math.radians(b[1] - a[1])
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(h))


def night_rate(at: datetime) -> float:
    h = at.hour
    if h in (23, 0, 1):
        return 0.4
    if h in (22, 2, 3):
        return 0.2
    return 0.0


def fare(road_m: float, at: datetime) -> dict:
    steps = max(0, math.ceil((road_m - BASE_M) / STEP_M))
    meter = BASE_FARE + steps * STEP_FARE
    surcharge = night_rate(at)
    total = int(round(meter * (1 + surcharge) / 100.0)) * 100
    return dict(meter=meter, surcharge=surcharge, total=total)


def siso_rule(region: str, o_in: bool, d_in: bool) -> tuple[bool, str]:
    if region == "서울":
        return True, "서울 택시라 시소를 쓸 수 있어요."
    if o_in and d_in:
        return True, f"{region} 택시지만 출발지·도착지가 모두 서울 안이라 시소를 쓸 수 있어요."
    where = "출발지" if not o_in else "도착지"
    return False, f"{region} 택시이고 {where}가 서울 밖이라 시소를 쓸 수 없어요. 등록한 카드(모의)로만 결제해요."


def quote(o: tuple[float, float], d: tuple[float, float], region: str, at: datetime | None = None) -> dict:
    at = at or datetime.now()
    if region not in REGIONS:
        raise SisoError("택시 사업구역을 골라 주세요.")
    line = straight_m(o, d)
    road = line * ROAD_FACTOR
    o_in, d_in = in_seoul(*o), in_seoul(*d)
    ok, why = siso_rule(region, o_in, d_in)
    f = fare(road, at)
    return dict(line_m=round(line), road_m=round(road), minutes=max(3, round(road / 1000 / 22 * 60)),  # 평균 22km/h(가안)
                o_in=o_in, d_in=d_in, siso_ok=ok, reason=why, **f)


def calls_today(session: Session, user_id: int, now: datetime) -> int:
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    return len(session.exec(select(TaxiRide).where(TaxiRide.user_id == user_id, TaxiRide.created_at >= start)).all())


def call(session: Session, user: User, origin: dict, dest: dict, region: str, now: datetime | None = None,
         limit: int | None = None) -> TaxiRide:
    now = now or datetime.now()
    if limit is not None and calls_today(session, user.id, now) >= limit:
        raise SisoError(f"오늘은 택시 호출을 {limit}번까지 할 수 있어요(가안).")
    if not dest.get("name"):
        raise SisoError("도착지를 골라 주세요.")
    q = quote((origin["lat"], origin["lng"]), (dest["lat"], dest["lng"]), region, now)
    if q["line_m"] < 200:
        raise SisoError("출발지와 도착지가 너무 가까워요.")
    rnd = random.Random(f"{user.id}-{now.isoformat()}")
    plate = f"{'서울' if region == '서울' else '경기'} {rnd.randint(10, 99)}바 {rnd.randint(1, 9)}***"
    ride = TaxiRide(user_id=user.id, status="assigned", region=region, company=rnd.choice(COMPANIES[region]), plate=plate,
                    driver=f"{rnd.choice('김이박최정강조윤장임')}○○ 기사(가상)", eta_min=rnd.randint(3, 7),
                    o_name=origin["name"], o_lat=origin["lat"], o_lng=origin["lng"],
                    d_name=dest["name"], d_lat=dest["lat"], d_lng=dest["lng"],
                    o_in=q["o_in"], d_in=q["d_in"], siso_ok=q["siso_ok"], reason=q["reason"],
                    road_m=q["road_m"], minutes=q["minutes"], fare=q["total"], created_at=now)
    session.add(ride)
    session.commit()
    session.refresh(ride)
    log_step(session, user.id, "taxi", f"택시 호출(모의) {ride.o_name} → {ride.d_name} · {region} 택시")
    return ride


def get(session: Session, user: User, ride_id: int) -> TaxiRide:
    ride = session.get(TaxiRide, ride_id)
    if not ride or ride.user_id != user.id:
        raise SisoError("호출 기록을 찾을 수 없어요.")
    return ride


def advance(session: Session, user: User, ride_id: int, to: str) -> TaxiRide:
    ride = get(session, user, ride_id)
    if to == "cancelled":
        if ride.status not in ("assigned", "arriving"):
            raise SisoError("탑승한 뒤에는 취소할 수 없어요.")
        ride.status = "cancelled"
    else:
        if to not in ("arriving", "onboard", "arrived") or STEPS.index(to) != STEPS.index(ride.status) + 1:
            return ride  # 순서가 아닌 요청(새로고침·중복 클릭)은 무시
        ride.status = to
    session.add(ride)
    session.commit()
    session.refresh(ride)
    return ride


def split(session: Session, user: User, ride: TaxiRide) -> dict:
    """결제 나눔: 시소 먼저(허용될 때), 부족분은 기본 카드(모의)."""
    avail = sp.available(session, user)
    use_siso = min(avail, ride.fare) if ride.siso_ok else 0
    card = sp.default_card(session, user.id)
    return dict(siso=use_siso, card=ride.fare - use_siso, card_label=sp.card_label(card) if card else "", has_card=bool(card),
                avail=avail)


def pay(session: Session, user: User, ride_id: int, now: datetime | None = None) -> TaxiRide:
    now = now or datetime.now()
    ride = get(session, user, ride_id)
    if ride.status == "paid":
        return ride
    if ride.status != "arrived":
        raise SisoError("하차한 뒤에 결제할 수 있어요.")
    s = split(session, user, ride)
    if s["card"] > 0 and not s["has_card"]:
        raise SisoError("남은 금액을 낼 카드(모의)가 없어요. 시소 페이에서 카드를 등록해 주세요.")
    if s["siso"]:
        user.balance -= s["siso"]
        session.add(Ledger(user_id=user.id, kind="use", amount=-s["siso"], at=now,
                           memo=f"{MEMO_PREFIX} · 택시 {ride.region} {ride.o_name}→{ride.d_name} · 시소 {s['siso']:,}"
                                f"{' + 카드 ' + format(s['card'], ',') + '원' if s['card'] else ''}"))
        session.add(user)
    ride.status, ride.siso_used, ride.card_used, ride.card_label, ride.paid_at = "paid", s["siso"], s["card"], s["card_label"], now
    session.add(ride)
    session.commit()
    session.refresh(ride)
    log_step(session, user.id, "use" if s["siso"] else "taxi", f"택시 결제(모의) {ride.fare:,}원 · 시소 {s['siso']:,} · 카드 {s['card']:,}")
    return ride


def origins(session: Session, user: User, event, store=None) -> list[dict]:
    """출발지 후보: 가게(있으면) → 행사장 → 서울 안 몇 곳. '현재 위치'는 화면에서 더한다."""
    out = []
    if store:
        out.append(dict(key=f"store:{store.id}", name=store.name, lat=store.lat, lng=store.lng))
    if event:
        out.append(dict(key="event", name=event.name, lat=event.lat, lng=event.lng))
    out += [dict(key=f"place:{i}", name=n, lat=a, lng=b) for i, (n, a, b) in enumerate(PLACES[:2])]
    out.append(dict(key="place:7", name=PLACES[7][0], lat=PLACES[7][1], lng=PLACES[7][2]))
    return out


def dests() -> list[dict]:
    return [dict(key=f"place:{i}", name=n, lat=a, lng=b, seoul=in_seoul(a, b)) for i, (n, a, b) in enumerate(PLACES)]


def total_used(session: Session) -> dict:
    rides = session.exec(select(TaxiRide).where(TaxiRide.status == "paid")).all()
    return dict(n=len(rides), siso=sum(r.siso_used for r in rides), card=sum(r.card_used for r in rides))
