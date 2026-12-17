"""시연용 예시 데이터(하루치). /ops 에서 넣고 뺀다.

- 실제 장부와 섞이지 않게 모든 행에 표시를 남긴다.
  · 이용자: token 이 'sample-' 로 시작, 이름 '예시 이용자 n'
  · 영수증: 승인번호 'SAMPLE…'
  · 장부 메모: '예시 데이터 · …'
- 넣어 둔 동안 Setting 'sample_data' 에 인원 수를 둔다. 화면은 이 값으로 '예시 데이터' 표시를 붙인다.
- 숫자는 기획안 목표 근처에서 흩어지게 만든 가상의 값이다(실측 아님).
"""
from __future__ import annotations

import json
import random
from datetime import datetime, timedelta

from sqlmodel import Session, delete, select

from . import payback as pb
from . import services as sv
from .models import Checkin, Ledger, Receipt, Setting, StepLog, Store, User

PREFIX = "sample-"
KEY = "sample_data"
MEMO = "예시 데이터"


def count(session: Session) -> int:
    s = session.get(Setting, KEY)
    try:
        return int(s.value) if s else 0
    except ValueError:
        return 0


def _set(session: Session, n: int | None) -> None:
    s = session.get(Setting, KEY)
    if n is None:
        if s:
            session.delete(s)
    else:
        if not s:
            s = Setting(key=KEY, value="0")
        s.value = str(n)
        session.add(s)


def remove(session: Session) -> int:
    ids = [u.id for u in session.exec(select(User).where(User.token.startswith(PREFIX))).all()]
    if ids:
        for model in (Checkin, Receipt, Ledger, StepLog):
            session.exec(delete(model).where(model.user_id.in_(ids)))
        session.exec(delete(User).where(User.id.in_(ids)))
    _set(session, None)
    session.commit()
    return len(ids)


def seed(session: Session, now: datetime | None = None, n: int = 120, seed_no: int = 20261218) -> int:
    """오늘 저녁 행사 관람객 n명이 골목으로 흩어진 하루치를 만든다. 이미 있으면 지우고 새로 만든다."""
    remove(session)
    now = (now or datetime.now()).replace(microsecond=0)
    rnd = random.Random(seed_no)
    event = sv.get_event(session)
    stores = session.exec(select(Store)).all()
    near = [s for s in stores if pb.haversine_m(s.lat, s.lng, event.lat, event.lng) <= event.radius_m] or stores
    month_start = now.replace(day=1, hour=0, minute=0, second=0)

    def receipt(u: User, st: Store, amount: int, at: datetime, checkin: Checkin | None, s_score: float) -> Receipt:
        low = 150 if s_score >= 0.6 else rnd.choice((0, 50))
        after = 200 if checkin else 0
        total = 200 + low + after
        r = Receipt(user_id=u.id, store_id=st.id, amount=amount, approval_no=f"SAMPLE{rnd.randrange(10**8):08d}",
                    paid_at=at, status="approved", after_applied=bool(checkin), checkin_id=checkin.id if checkin else None,
                    breakdown_json=json.dumps(dict(total_bp=total, base_bp=200, low_demand_bp=low, after_bp=after, action_bp=0, promo_bp=0)),
                    scores_json=json.dumps(dict(s=round(s_score, 2))), rate_bp=total, siso=amount * total // 10_000,
                    created_at=at, decided_at=at + timedelta(minutes=rnd.randint(3, 40)))
        session.add(r); session.flush()
        session.add(Ledger(user_id=u.id, kind="earn", amount=r.siso, memo=f"{MEMO} · {st.name} 적립", receipt_id=r.id,
                           store_id=st.id, at=r.decided_at))
        u.balance += r.siso
        session.add(StepLog(user_id=u.id, step="earn", detail=MEMO, at=r.decided_at))
        return r

    # 가정값(기획안 8 목표 근처가 나오도록 고른 값, 실측 아님)
    CONVERT = 0.31          # 인증 후 2시간 안에 골목 제휴점 결제
    REGULAR = 0.84          # 결제자 중 이미 그 가게 손님(지난달 첫 방문) → 이번 달 결제는 증가분 아님
    EXTRA_VISITS = (0, 1, 1, 2)  # 단골이 이번 달 앞서 더 온 횟수
    USE_SHARE = (0.35, 0.65)        # 적립한 시소 중 이미 쓴 비율(평균 약 50%)
    last_month = month_start - timedelta(days=1)
    # 비율이 표본 운에 흔들리지 않게 인원을 정해서 나눈다
    order = list(range(1, n + 1)); rnd.shuffle(order)
    k = round(n * CONVERT)
    converters = order[:k]
    regulars = set(converters[:round(k * REGULAR)])
    converters = set(converters)
    for i in range(1, n + 1):
        u = User(name=f"예시 이용자 {i}", token=f"{PREFIX}{i:03d}-{rnd.randrange(10**6):06d}")
        session.add(u); session.flush()
        at = now - timedelta(minutes=rnd.randint(40, 300))  # 관람 인증: 오늘 저녁
        c = Checkin(user_id=u.id, event_id=event.id, qr_code=event.qr_code, lat=event.lat, lng=event.lng,
                    demo_location=True, at=at)
        session.add(c); session.flush()
        session.add(StepLog(user_id=u.id, step="checkin", detail=MEMO, at=at))
        session.add(StepLog(user_id=u.id, step="map_view", detail=MEMO, at=at + timedelta(minutes=2)))
        if i in converters:
            st = rnd.choice(near)
            if i in regulars:
                first = last_month.replace(day=rnd.randint(1, last_month.day), hour=20, minute=rnd.randint(0, 59))
                receipt(u, st, rnd.randrange(28, 46) * 1000, first, None, rnd.uniform(0.2, 0.7))
                for _ in range(EXTRA_VISITS[i % len(EXTRA_VISITS)]):
                    if now.day > 1:
                        prev = month_start + timedelta(days=rnd.randint(0, now.day - 2), hours=19, minutes=rnd.randint(0, 120))
                        receipt(u, st, rnd.randrange(28, 46) * 1000, prev, None, rnd.uniform(0.3, 0.8))
            # 오늘 결제: 인증 후 30~85분(체류 중앙값 약 1시간)
            pay_at = min(now, at + timedelta(minutes=rnd.randint(30, 85)))
            receipt(u, st, rnd.randrange(30, 52) * 1000, pay_at, c, rnd.uniform(0.35, 0.9))
        if u.balance:
            use = int(u.balance * rnd.uniform(*USE_SHARE)) // 100 * 100
            if use:
                u.balance -= use
                session.add(Ledger(user_id=u.id, kind="use", amount=-use, memo=f"{MEMO} · 할인권·교통 사용",
                                   at=now - timedelta(minutes=rnd.randint(1, 20))))
        session.add(u)
    _set(session, n)
    session.commit()
    return n
