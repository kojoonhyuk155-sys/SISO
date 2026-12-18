"""시소로 숙박 예약(12/18 v9).

행사·골목에서 늦게까지 머문 뒤 근처에서 묵는 '체류형 야간 관광'을 시소로 잇는다.
- 숙소는 시연용 가상 숙소다(이름·가격은 가안). 실제 예약·결제는 일어나지 않는다.
- 시소는 숙박 요금의 30%까지(제휴 상품 공통 규칙, growth.PARTNER_SISO_BP), 나머지는 등록 카드(모의)로 낸다.
- SISO는 숙박 요금의 예약 수수료를 받는다(가정 10%: 국내 숙박 예약 플랫폼 중개수수료가 대략 10~15%).
"""
from __future__ import annotations

import random
from datetime import date, datetime, timedelta

from sqlmodel import Session, select

from app import growth as gr
from app import services as sv
from app.models import Ledger, StayBooking, User

STAY_FEE_BP = 1_000  # 예약 수수료 10%(가정)
MAX_NIGHTS = 3
STAY_RULE = "시소는 숙박 요금의 30%까지 · 나머지는 등록 카드 · 체크인 전날까지 취소하면 시소는 그대로 돌려받아요"

# 시연용 가상 숙소: 야간 행사장·골목·야경명소 가까이. lat/lng 는 지역 대표 좌표(가안).
STAYS = [
    dict(key="st-01", name="동대문 밤골목 게스트하우스", area="DDP · 신당", kind="게스트하우스", emoji="🛏️",
         lat=37.5652, lng=127.0138, room="2인실(더블)", max_guests=2, price=59_000, rooms=6,
         late="새벽 2시까지 체크인", near="DDP 도보 8분 · 신당 골목 가게 15곳",
         tags=("늦은 체크인", "공용 라운지")),
    dict(key="st-02", name="을지로 레트로 스테이", area="을지로 · 종로", kind="부티크 호텔", emoji="🏨",
         lat=37.5663, lng=126.9910, room="스탠다드 더블", max_guests=2, price=89_000, rooms=8,
         late="24시간 프런트", near="을지로3가역 도보 3분 · 노가리 골목",
         tags=("24시간 프런트", "역세권")),
    dict(key="st-03", name="낙산 성곽 한옥스테이", area="낙산공원 · 혜화", kind="한옥스테이", emoji="🏯",
         lat=37.5790, lng=127.0060, room="온돌 2인실", max_guests=3, price=119_000, rooms=4,
         late="자정까지 체크인", near="야경명소 낙산공원 도보 5분",
         tags=("야경명소 근처", "한옥 체험")),
    dict(key="st-04", name="광장시장 앞 비즈니스 호텔", area="종로5가 · 광장시장", kind="비즈니스 호텔", emoji="🏢",
         lat=37.5701, lng=126.9990, room="트윈룸", max_guests=2, price=79_000, rooms=10,
         late="24시간 프런트", near="광장시장 도보 2분 · 청계천",
         tags=("24시간 프런트", "시장 야식")),
    dict(key="st-05", name="여의도 한강뷰 스테이", area="여의도 · 한강공원", kind="호텔", emoji="🌉",
         lat=37.5262, lng=126.9338, room="한강뷰 더블", max_guests=2, price=149_000, rooms=5,
         late="새벽 1시까지 체크인", near="여의도 한강공원 도보 6분 · 불꽃놀이 행사장",
         tags=("한강 야경", "행사장 근처")),
]


def stay(key: str) -> dict | None:
    return next((s for s in STAYS if s["key"] == key), None)


def _nights(b: StayBooking) -> set[date]:
    return {b.check_in + timedelta(days=i) for i in range(b.nights)}


def booked_rooms(session: Session, key: str, day: date) -> int:
    bs = session.exec(select(StayBooking).where(StayBooking.stay_key == key, StayBooking.status == "booked")).all()
    return sum(1 for b in bs if day in _nights(b))


def stays(session: Session, day: date) -> list[dict]:
    return [dict(s, left=max(0, s["rooms"] - booked_rooms(session, s["key"], day)), cap=gr.siso_cap(s["price"]))
            for s in STAYS]


def quote(session: Session, user: User, key: str, check_in: date, nights: int, guests: int,
          siso_want: int | None = None) -> dict:
    s = stay(key)
    if not s:
        raise sv.SisoError("숙소를 찾을 수 없어요.")
    today = datetime.now().date()
    if check_in < today:
        raise sv.SisoError("지난 날짜는 예약할 수 없어요.")
    if check_in > today + timedelta(days=60):
        raise sv.SisoError("60일 안의 날짜만 예약할 수 있어요.")
    if not 1 <= nights <= MAX_NIGHTS:
        raise sv.SisoError(f"{MAX_NIGHTS}박까지 예약할 수 있어요.")
    if not 1 <= guests <= s["max_guests"]:
        raise sv.SisoError(f"이 방은 {s['max_guests']}명까지예요.")
    for i in range(nights):
        if booked_rooms(session, key, check_in + timedelta(days=i)) >= s["rooms"]:
            raise sv.SisoError("그 날짜에는 남은 방이 없어요. 다른 날짜를 골라 주세요.")
    total = s["price"] * nights
    pay = gr.split_partner(session, user, total, siso_want)
    return dict(pay, stay=s, check_in=check_in, nights=nights, guests=guests, total=total,
                fee=total * STAY_FEE_BP // 10_000)


def book(session: Session, user: User, key: str, check_in: date, nights: int, guests: int,
         siso_want: int | None = None, now: datetime | None = None) -> StayBooking:
    now = now or datetime.now()
    q = quote(session, user, key, check_in, nights, guests, siso_want)
    s = q["stay"]
    b = StayBooking(user_id=user.id, stay_key=key, name=s["name"], room=s["room"], check_in=check_in, nights=nights,
                    guests=guests, total=q["total"], siso=q["siso"], card=q["card"], card_label=q["card_label"],
                    fee=q["fee"], code=f"ST{random.SystemRandom().randint(0, 999_999):06d}", created_at=now)
    user.balance -= q["siso"]
    session.add_all([b, user])
    if q["siso"]:
        session.add(Ledger(user_id=user.id, kind="stay", amount=-q["siso"], at=now,
                           memo=f"숙박 예약 · {s['name']} {nights}박"))
    session.commit()
    session.refresh(b)
    sv.log_step(session, user.id, "use", f"숙박 예약 · {s['name']} {check_in:%m.%d} {nights}박 · "
                f"{q['total']:,}원(시소 {q['siso']:,} + 카드 {q['card']:,})")
    return b


def cancel(session: Session, user: User, b: StayBooking, now: datetime | None = None) -> StayBooking:
    now = now or datetime.now()
    if b.user_id != user.id:
        raise sv.SisoError("내 예약이 아니에요.")
    if b.status != "booked":
        raise sv.SisoError("이미 취소한 예약이에요.")
    if b.check_in <= now.date():
        raise sv.SisoError("체크인 당일에는 앱에서 취소할 수 없어요. 숙소에 문의해 주세요.")
    b.status = "cancelled"
    session.add(b)
    if b.siso:
        user.balance += b.siso
        session.add_all([user, Ledger(user_id=user.id, kind="stay_refund", amount=b.siso, at=now,
                                      memo=f"숙박 취소 · {b.name}")])
    session.commit()
    sv.log_step(session, user.id, "stay_cancel", f"{b.name} {b.code}")
    return b


def bookings(session: Session, user_id: int) -> list[StayBooking]:
    return list(session.exec(select(StayBooking).where(StayBooking.user_id == user_id)
                             .order_by(StayBooking.created_at.desc())).all())


def revenue(session: Session) -> dict:
    bs = session.exec(select(StayBooking).where(StayBooking.status == "booked")).all()
    return dict(stay_count=len(bs), stay_sales=sum(b.total for b in bs), stay_fee=sum(b.fee for b in bs),
                stay_fee_bp=STAY_FEE_BP)
