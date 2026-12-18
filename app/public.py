"""공개 시연 모드(PUBLIC_DEMO=1): 인터넷에 올린 시연 URL에서 심사위원·참가자가 로그인 없이 써 보게 한다.

- 첫 화면(/)은 시연 안내 페이지, 고객 앱은 /customer
- 운영 보조(/ops)는 성과·정산·규칙·점포 점수 읽기 전용. 데이터를 바꾸는 요청은 모두 403
  (프록시 뒤에서는 접속 주소를 믿을 수 없으므로 X-Forwarded-For와 상관없이 '노트북 전용'을 끈다)
- 방문자별 '내 체험 처음부터'(내 기록만 지움), 결제·영수증 금액·횟수 상한(가안)
기본은 꺼짐이라 노트북 시연 동작은 그대로다.
"""
from __future__ import annotations

import os
from datetime import datetime, time

from sqlalchemy import text
from sqlmodel import Session, SQLModel, select

MAX_AMOUNT = 300_000         # 결제·영수증 1건 최대 금액(원, 가안)
MAX_RECEIPTS_PER_DAY = 10    # 방문자 1명이 하루에 올릴 수 있는 영수증(가안)
MAX_COUNTER_TRIES_PER_DAY = 20  # '카운터에서 결제해 보기'로 만드는 결제 건(가안)
SAMPLE_CODE = "EVENT_01"
TRY_STORE_ID = 1             # 혼자 결제 체험에 쓰는 시연 가게
TRY_AMOUNT = 32_000


def on() -> bool:
    return os.getenv("PUBLIC_DEMO", "").strip().lower() in ("1", "true", "yes", "on")


def is_mobile(ua: str) -> bool:
    ua = (ua or "").lower()
    return any(k in ua for k in ("android", "iphone", "ipad", "mobile"))


def _today_start(now: datetime) -> datetime:
    return datetime.combine(now.date(), time.min)


def receipts_today(session: Session, user_id: int, now: datetime) -> int:
    from app.models import Receipt
    return len(session.exec(select(Receipt.id).where(Receipt.user_id == user_id,
                                                     Receipt.created_at >= _today_start(now))).all())


def restart_visitor(session: Session, user) -> int:
    """이 방문자의 체험 기록만 지운다(다른 사람 데이터는 그대로). 지운 줄 수를 돌려준다."""
    n = 0
    for table in SQLModel.metadata.sorted_tables:
        if table.name == "user" or "user_id" not in table.c:
            continue
        n += session.execute(text(f'DELETE FROM "{table.name}" WHERE user_id = :u'), {"u": user.id}).rowcount or 0
    user.balance = 0
    session.add(user)
    session.commit()
    return n
