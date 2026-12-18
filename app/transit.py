"""교통에 시소 쓰기(모의). 기획안 4-3: 서울 안 운행분만, 음주 후 따릉이는 막고 대중교통·택시로 안내.
본선은 모의 결제만 하고, 이후 단계는 카드사 캐시백 → 서울시 마일리지 연동(기획안 로드맵)이다.

요금 근거(2026-12 확인):
- 따릉이 일일권 1시간 1,000원·2시간 2,000원 (서울시 내 손안에 서울, 2025-11 '따릉이 10년' 기사)
- 지하철 성인 교통카드 기본요금 1,550원 (서울시 교통 요금 안내, 2025-06-28 기준)
- 시내버스 성인 교통카드 1,500원 (서울시 교통 요금 안내, 2023-08-12 기준)
- 기후동행카드 단기권(1·2·3·5·7일권): 여행객·단기 방문자용으로 '지속 운영'. 30일권 선불 충전만 2026-08-31 종료.
  출처: 서울시 미디어허브 Q&A(2026-08-12, 09-17 수정), 서울시 교통 누리집 기후동행카드 FAQ.
  2026-10-01부터 서울 지하철·인천공항 하차·서울 시내/마을/심야버스(경기도 제외). 따릉이는 포함 안 됨.
  7일권 일반 20,000원은 공식 확인. 1일 5,000·2일 8,000·3일 10,000·5일 15,000원은 공식 확인 전(가안).
"""
from __future__ import annotations

import secrets
from datetime import datetime

from sqlmodel import Session, select

from app.models import Ledger, Receipt, Store, TransitCard, User
from app.services import SisoError, log_step

CARD_TYPES = ("티머니", "캐시비", "후불 교통카드")
FARES = {
    "bike1": ("따릉이 1시간권", 1_000),
    "bike2": ("따릉이 2시간권", 2_000),
    "climate1": ("기후동행카드 단기권 1일", 5_000),
    "climate2": ("기후동행카드 단기권 2일", 8_000),
    "climate3": ("기후동행카드 단기권 3일", 10_000),
    "climate5": ("기후동행카드 단기권 5일", 15_000),
    "climate7": ("기후동행카드 단기권 7일", 20_000),
    "subway": ("지하철 기본요금(서울 구간)", 1_550),
    # 위 기후동행 단기권 중 공식 문서로 가격을 확인한 것(나머지는 화면에 '가안')
    "bus": ("서울 시내버스", 1_500),
}
CONFIRMED = {"climate7"}
MEMO_PREFIX = "교통 사용"
BIKE_SITE = "https://www.bikeseoul.com"  # 서울시설공단 공식 따릉이 사이트(앱 스킴은 공식 확인이 안 돼 쓰지 않음)


def drank_today(session: Session, user_id: int, now: datetime) -> bool:
    """오늘 주점 결제(대기·승인)가 있으면 따릉이 결제를 막는다."""
    stores = {s.id: s for s in session.exec(select(Store)).all()}
    for r in session.exec(select(Receipt).where(Receipt.user_id == user_id, Receipt.status != "rejected")).all():
        s = stores.get(r.store_id)
        if s and s.category == "주점" and r.paid_at.date() == now.date():
            return True
    return False


def card_of(session: Session, user_id: int) -> TransitCard | None:
    return session.exec(select(TransitCard).where(TransitCard.user_id == user_id)
                        .order_by(TransitCard.id.desc())).first()


def register_card(session: Session, user: User, card_type: str, nickname: str, last4: str) -> TransitCard:
    raise SisoError(REMOVED_MSG)


def _register_card_old(session: Session, user: User, card_type: str, nickname: str, last4: str) -> TransitCard:
    if card_type not in CARD_TYPES:
        raise SisoError("카드 종류를 골라 주세요.")
    digits = "".join(ch for ch in last4 if ch.isdigit())
    if len(digits) != 4 or len(last4.strip()) != 4:
        raise SisoError("카드 번호는 끝 4자리 숫자만 넣어 주세요. 전체 번호는 받지 않아요.")
    nickname = (nickname or "내 교통카드").strip()[:20]
    for old in session.exec(select(TransitCard).where(TransitCard.user_id == user.id)).all():
        session.delete(old)
    card = TransitCard(user_id=user.id, card_type=card_type, nickname=nickname, last4=digits)
    session.add(card)
    session.commit()
    session.refresh(card)
    log_step(session, user.id, "transit", f"{card_type} ****{digits} 등록")
    return card


def set_auto_pay(session: Session, user: User, on: bool) -> TransitCard:
    raise SisoError(REMOVED_MSG)


def _set_auto_pay_old(session: Session, user: User, on: bool) -> TransitCard:
    card = card_of(session, user.id)
    if not card:
        raise SisoError("교통카드를 먼저 등록해 주세요.")
    card.auto_pay = on
    session.add(card)
    session.commit()
    return card


# 12/18 v9: 시소로 교통카드를 충전·자동 차감하는 기능은 뺐다(지하철·버스는 기후동행카드 단기권이 같은 역할).
# 시소로 내는 이동은 SISO 제휴 택시와 따릉이만 남긴다.
REMOVED_MSG = "시소로 교통카드를 충전·차감하는 기능은 없어졌어요. 지하철·버스는 기후동행카드 단기권을 써 주세요."
PAY_KEYS = ("bike1", "bike2")


def pay(session: Session, user: User, key: str, now: datetime | None = None) -> tuple[Ledger, str]:
    """시소로 따릉이 일일권 결제(모의). 모의 이용권 번호를 돌려준다."""
    now = now or datetime.now()
    if key in FARES and key not in PAY_KEYS:
        raise SisoError(REMOVED_MSG)
    if key not in FARES:
        raise SisoError("결제할 교통수단을 골라 주세요.")
    name, amount = FARES[key]
    if key.startswith("bike") and drank_today(session, user.id, now):
        raise SisoError("오늘 주점 결제가 있어 따릉이는 시소로 결제할 수 없어요. 지하철·버스·택시로 안전하게 귀가해 주세요.")
    card = card_of(session, user.id)
    if key in ("subway", "bus"):
        if not card:
            raise SisoError("교통카드가 등록돼 있지 않아요.")
        if not card.auto_pay:
            raise SisoError("교통카드 자동 차감이 꺼져 있어요.")
    if amount > user.balance:
        raise SisoError(f"시소가 부족해요. {name}에 {amount:,}시소가 필요해요(잔액 {user.balance:,}).")
    code = ""
    memo = f"{MEMO_PREFIX} · {name} {amount:,}원"
    if key.startswith("bike") or key.startswith("climate"):
        code = f"{secrets.randbelow(10**8):08d}"
        memo += f" · 이용권 번호 {code[:4]}-{code[4:]}"
    else:
        memo += f" · {card.card_type} ****{card.last4}"
    user.balance -= amount
    entry = Ledger(user_id=user.id, kind="use", amount=-amount, memo=memo, at=now)
    session.add_all([user, entry])
    session.commit()
    session.refresh(entry)
    log_step(session, user.id, "use", memo)
    return entry, code
