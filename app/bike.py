"""따릉이 타기: 이용권 고르기 → 대여소 → 자전거 번호(QR) → 주행 → 반납 → 정산 → 결제 → 영수증.

실제 따릉이 대여·잠금 해제·결제 API는 없다. 화면 안에서만 진행하는 흐름이다.
- 요금(서울시 공식 안내): 일일권 1시간 1,000원 · 2시간 2,000원, 초과 5분마다 200원.
- 대여소: 서울 열린데이터광장 따릉이 실시간 대여정보(DDP 1km, 마지막 저장값 포함)가 있으면 그 이름을 쓰고,
  없으면 일반 이름을 쓴다.
- 주행 시간은 '빨리 가기'(10·30분)로 앞당긴다. 실제 시계와 무관.
- 결제: 시소 먼저, 부족분은 기본 카드. 교통 사용처라 페이백은 없다.
- 오늘 주점 결제가 있으면 대여를 막고 택시를 권한다(기획안 4-3, 음주 후 자전거 금지).
"""
from __future__ import annotations

import math
import random
import re
from datetime import datetime

from sqlmodel import Session, select

from app import pay as sp
from app.models import BikeRide, Ledger, User
from app.services import SisoError, log_step
from app.transit import MEMO_PREFIX, drank_today

PASSES = {"1h": ("1시간권", 1_000, 60), "2h": ("2시간권", 2_000, 120)}
OVER_MIN, OVER_FEE = 5, 200
MAX_RIDE_MIN = 300
MAX_RIDES_PER_DAY = 10  # 공개 사이트 남용 방지
STEPS = ["riding", "returned", "paid"]
STEP_LABELS = {"riding": "주행 중", "returned": "반납 완료 · 결제", "paid": "결제 완료", "cancelled": "대여 취소"}
DRANK_MSG = "오늘 주점 결제가 있어 따릉이를 빌릴 수 없어요. 술을 마신 날은 택시·지하철·버스로 안전하게 귀가해 주세요."
FALLBACK = [  # 실시간 정보가 없을 때 쓰는 일반 이름(DDP 주변)
    dict(name="동대문역사문화공원역 1번 출구", lat=37.5663, lng=127.0085, bikes=12, racks=20),
    dict(name="DDP 정문", lat=37.5671, lng=127.0095, bikes=8, racks=15),
    dict(name="동대문 패션타운", lat=37.5690, lng=127.0110, bikes=5, racks=15),
    dict(name="을지로6가 교차로", lat=37.5660, lng=127.0060, bikes=9, racks=12),
    dict(name="청계천 오간수교", lat=37.5697, lng=127.0080, bikes=4, racks=10),
    dict(name="신당역 10번 출구", lat=37.5655, lng=127.0175, bikes=7, racks=15),
]


def stations(n: int = 8) -> tuple[list[dict], str]:
    """대여소 목록(가까운 순)과 출처."""
    try:
        from app.providers import seoul
        data, _, src = seoul.bikes.get()
    except Exception:  # 캐시를 못 읽어도 흐름은 이어간다
        data, src = None, ""
    rows = [dict(name=b["name"], lat=b["lat"], lng=b["lng"], bikes=int(b.get("bikes", 0)), racks=int(b.get("racks", 0)))
            for b in (data or []) if b.get("name")]
    if rows:
        return rows[:n], f"서울시 따릉이 대여 정보 · {src}" if src else "서울시 따릉이 대여 정보"
    return FALLBACK[:n], ""


def station(name: str) -> dict | None:
    rows, _ = stations(50)
    return next((s for s in rows if s["name"] == name), None)


def over_fee(minutes: int, allowed: int) -> int:
    over = max(0, minutes - allowed)
    return math.ceil(over / OVER_MIN) * OVER_FEE


def rides_today(session: Session, user_id: int, now: datetime) -> int:
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    return len(session.exec(select(BikeRide).where(BikeRide.user_id == user_id, BikeRide.created_at >= start)).all())


def active(session: Session, user_id: int) -> BikeRide | None:
    return session.exec(select(BikeRide).where(BikeRide.user_id == user_id, BikeRide.status.in_(["riding", "returned"]))
                        .order_by(BikeRide.id.desc())).first()


def clean_bike_no(raw: str) -> str:
    """자전거 번호: 숫자 5자리(예: SPB-12345의 12345). QR에 'SPB-12345' 형태로 들어와도 숫자만 쓴다."""
    digits = re.sub(r"\D", "", raw or "")
    if len(digits) != 5:
        raise SisoError("자전거 번호 5자리를 넣어 주세요. 핸들 아래 QR 옆에 SPB-12345처럼 적혀 있어요.")
    return f"SPB-{digits}"


def rent(session: Session, user: User, pass_key: str, start: str, bike_no: str, now: datetime | None = None,
         limit: int | None = None) -> BikeRide:
    now = now or datetime.now()
    if drank_today(session, user.id, now):
        raise SisoError(DRANK_MSG)
    if pass_key not in PASSES:
        raise SisoError("이용권을 골라 주세요.")
    st = station(start)
    if not st:
        raise SisoError("대여소를 골라 주세요.")
    if active(session, user.id):
        raise SisoError("타고 있는 자전거가 있어요. 먼저 반납해 주세요.")
    if limit is not None and rides_today(session, user.id, now) >= limit:
        raise SisoError(f"오늘은 따릉이를 {limit}번까지 빌릴 수 있어요.")
    bike = clean_bike_no(bike_no) if bike_no.strip() else f"SPB-{random.Random(f'{user.id}-{now.isoformat()}').randint(10000, 99999)}"
    name, base, allowed = PASSES[pass_key]
    ride = BikeRide(user_id=user.id, status="riding", pass_key=pass_key, pass_name=name, base_fee=base, allowed_min=allowed,
                    bike_no=bike, start_name=st["name"], start_lat=st["lat"], start_lng=st["lng"], started_at=now, created_at=now)
    session.add(ride)
    session.commit()
    session.refresh(ride)
    log_step(session, user.id, "bike", f"따릉이 대여 {bike} · {st['name']} · {name}")
    return ride


def get(session: Session, user: User, ride_id: int) -> BikeRide:
    ride = session.get(BikeRide, ride_id)
    if not ride or ride.user_id != user.id:
        raise SisoError("대여 기록을 찾을 수 없어요.")
    return ride


def forward(session: Session, user: User, ride_id: int, minutes: int) -> BikeRide:
    ride = get(session, user, ride_id)
    if ride.status != "riding":
        return ride
    if minutes not in (1, 5, 10, 30):
        raise SisoError("빨리 가기는 10분·30분 단위예요.")
    ride.ride_min = min(MAX_RIDE_MIN, ride.ride_min + minutes)
    session.add(ride)
    session.commit()
    session.refresh(ride)
    return ride


def give_back(session: Session, user: User, ride_id: int, end: str, now: datetime | None = None) -> BikeRide:
    now = now or datetime.now()
    ride = get(session, user, ride_id)
    if ride.status != "riding":
        return ride
    st = station(end)
    if not st:
        raise SisoError("반납할 대여소를 골라 주세요.")
    ride.ride_min = max(ride.ride_min, 1)
    ride.end_name, ride.end_lat, ride.end_lng, ride.returned_at = st["name"], st["lat"], st["lng"], now
    ride.over_fee = over_fee(ride.ride_min, ride.allowed_min)
    ride.total = ride.base_fee + ride.over_fee
    ride.status = "returned"
    session.add(ride)
    session.commit()
    session.refresh(ride)
    log_step(session, user.id, "bike", f"따릉이 반납 {ride.bike_no} · {st['name']} · {ride.ride_min}분")
    return ride


def cancel(session: Session, user: User, ride_id: int) -> BikeRide:
    """잠금 해제 직후(주행 0분)만 취소된다."""
    ride = get(session, user, ride_id)
    if ride.status != "riding" or ride.ride_min > 0:
        raise SisoError("달리기 시작한 뒤에는 취소할 수 없어요. 반납해 주세요.")
    ride.status = "cancelled"
    session.add(ride)
    session.commit()
    session.refresh(ride)
    return ride


def split(session: Session, user: User, ride: BikeRide) -> dict:
    avail = sp.available(session, user)
    use_siso = min(avail, ride.total)
    card = sp.default_card(session, user.id)
    return dict(siso=use_siso, card=ride.total - use_siso, card_label=sp.card_label(card) if card else "", has_card=bool(card),
                avail=avail)


def pay(session: Session, user: User, ride_id: int, now: datetime | None = None) -> BikeRide:
    now = now or datetime.now()
    ride = get(session, user, ride_id)
    if ride.status == "paid":
        return ride
    if ride.status != "returned":
        raise SisoError("반납한 뒤에 결제할 수 있어요.")
    s = split(session, user, ride)
    if s["card"] > 0 and not s["has_card"]:
        raise SisoError("남은 금액을 낼 카드가 없어요. 카드사와 끝 4자리만 넣어 등록해 주세요.")
    if s["siso"]:
        user.balance -= s["siso"]
        session.add(Ledger(user_id=user.id, kind="use", amount=-s["siso"], at=now,
                           memo=f"{MEMO_PREFIX} · 따릉이 {ride.pass_name} {ride.start_name}→{ride.end_name} · {ride.ride_min}분"
                                f" · 시소 {s['siso']:,}{' + 카드 ' + format(s['card'], ',') + '원' if s['card'] else ''}"))
        session.add(user)
    ride.status, ride.siso_used, ride.card_used, ride.card_label, ride.paid_at = "paid", s["siso"], s["card"], s["card_label"], now
    session.add(ride)
    session.commit()
    session.refresh(ride)
    log_step(session, user.id, "use" if s["siso"] else "bike", f"따릉이 결제 {ride.total:,}원 · 시소 {s['siso']:,} · 카드 {s['card']:,}")
    return ride


def total_used(session: Session) -> dict:
    rides = session.exec(select(BikeRide).where(BikeRide.status == "paid")).all()
    return dict(n=len(rides), siso=sum(r.siso_used for r in rides), card=sum(r.card_used for r in rides))
