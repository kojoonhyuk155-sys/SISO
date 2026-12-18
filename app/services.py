"""화면과 산식 사이의 업무 규칙: 점수 계산, 영수증 제출·승인·환불, 시소 사용, 단계 기록."""
from __future__ import annotations

import json
import os
from datetime import datetime, timedelta
from typing import Optional

from sqlmodel import Session, select

from app import payback as pb
from app.db import get_setting
from app.models import Checkin, CongestionLog, Event, Ledger, PayCard, Receipt, StepLog, Store, User
from app.providers.citydata import get_congestion

STEPS = [
    ("checkin", "관람 QR 인증"),
    ("map_view", "지도 조회"),
    ("receipt_submit", "영수증 제출"),
    ("earn", "시소 적립"),
    ("use", "시소 사용"),
]
STEP_LABELS = dict(STEPS) | {"store_view": "점포 상세 조회", "spot": "명소 방문 적립", "reserve": "예약", "fraud": "부정 의심", "transit": "교통카드 등록", "taxi": "제휴 택시", "bike": "따릉이", "stay_cancel": "숙박 취소", "mall": "시소몰 주문", "hotdeal": "시소 핫딜"}


class SisoError(Exception):
    pass


class DuplicateApprovalError(SisoError):
    pass


# ── 공통 ────────────────────────────────────────────────
def log_step(session: Session, user_id: int, step: str, detail: str | None = None, *, commit: bool = True) -> None:
    session.add(StepLog(user_id=user_id, step=step, detail=detail))
    if commit:
        session.commit()


def get_event(session: Session) -> Event:
    """대표 행사(서울라이트 DDP). 운영 지표·사장님 화면의 기준."""
    return session.exec(select(Event).where(Event.demo == False).order_by(Event.id)).first() \
        or session.exec(select(Event).order_by(Event.id)).first()  # noqa: E712


def demo_events(session: Session) -> list[Event]:
    return list(session.exec(select(Event).where(Event.demo == True).order_by(Event.qr_code)).all())  # noqa: E712


def demo_info(code: str) -> dict:
    from app.seed import DEMO_EVENTS
    return DEMO_EVENTS.get(code, {})


def checkin_event(session: Session, qr: str) -> Optional[Event]:
    """관람 QR 값에 맞는 행사. 대표 행사 QR은 그대로, 시연 행사 코드(EVENT_0x)는 대소문자·앞뒤 공백 무시."""
    qr = (qr or "").strip()
    if not qr:
        return None
    main = get_event(session)
    if main and qr == main.qr_code:
        return main
    return session.exec(select(Event).where(Event.demo == True, Event.qr_code == qr.upper())).first()  # noqa: E712


def event_of(session: Session, checkin: Optional[Checkin]) -> Event:
    """인증한 행사(인증이 없으면 대표 행사)."""
    ev = session.get(Event, checkin.event_id) if checkin else None
    return ev or get_event(session)


NEAREST_FALLBACK = 5  # 시연 행사 반경 안에 제휴점이 없으면 가장 가까운 제휴점 몇 곳을 애프터 대상으로


def venue_stores(session: Session, event: Event) -> tuple[set[int], bool]:
    """애프터 대상 제휴점 id. 반경 안 제휴점, 시연 행사인데 반경 안에 하나도 없으면 가장 가까운 곳들.
    (id 집합, 가까운 곳으로 대신했는지)"""
    stores = session.exec(select(Store)).all()
    dist = {s.id: pb.haversine_m(s.lat, s.lng, event.lat, event.lng) for s in stores}
    inside = {i for i, d in dist.items() if d <= event.radius_m}
    if inside or not event.demo:
        return inside, False
    return set(sorted(dist, key=dist.get)[:NEAREST_FALLBACK]), True


# 시연 편의(12/18 v8.2): 새 방문자는 시소 50,000과 모의 카드 1장을 가진 채 시작한다(환경변수로 끌 수 있음).
START_SISO = int(os.getenv("SISO_START_SISO", "50000") or 0)
START_CARD = os.getenv("SISO_START_CARD", "1") == "1"
START_CARD_INFO = dict(company="신한카드", nickname="생활비 카드", last4="1234")


def welcome(session: Session, user: User) -> None:
    """새 방문자(또는 '내 체험 처음부터')에게 시작 시소와 모의 카드를 준다. 카드는 카드사·별칭·끝 4자리만."""
    if START_SISO > 0:
        user.balance += START_SISO
        session.add_all([user, Ledger(user_id=user.id, kind="welcome", amount=START_SISO, memo="가입 축하 시소")])
    if START_CARD and not session.exec(select(PayCard).where(PayCard.user_id == user.id)).first():
        session.add(PayCard(user_id=user.id, is_default=True, **START_CARD_INFO))
    session.commit()
    session.refresh(user)


def user_for_token(session: Session, token: str) -> User:
    """기기 쿠키 토큰으로 이용자를 찾고, 없으면 '방문자 N'을 새로 만든다."""
    user = session.exec(select(User).where(User.token == token)).first()
    if user:
        return user
    n = len(session.exec(select(User.id)).all()) + 1
    user = User(name=f"방문자 {n}", token=token)
    session.add(user)
    try:
        session.commit()
    except Exception:  # 같은 기기의 동시 첫 요청: 먼저 만든 이용자를 쓴다
        session.rollback()
        return session.exec(select(User).where(User.token == token)).one()
    session.refresh(user)
    welcome(session, user)
    return user


def congestion(session: Session) -> tuple[str, str]:
    level, source = get_congestion(get_setting(session, "congestion_mock", "보통"))
    last = session.exec(select(CongestionLog).order_by(CongestionLog.at.desc())).first()
    if not last or last.level != level:  # 값이 바뀐 시각만 남긴다
        session.add(CongestionLog(level=level, source=source))
        session.commit()
    return level, source


def store_full(store: Store) -> bool:
    """좌석이 다 찼으면 저수요 가산을 멈춘다. 예약 자료가 있으면 예약 ≥ 좌석, 없으면 점주 입력 빈자리 '없음'."""
    if store.reservations is not None:
        return store.seats > 0 and store.reservations >= store.seats
    return store.vacancy == "없음"


def promo_for(store: Store, at: datetime) -> int:
    """가게 선택 가산(0~1%p): 가게가 켜 두면 야간 결제 내내 붙는다(v2)."""
    return max(0, min(pb.PROMO_MAX_BP, store.promo_bp or 0))


def active_checkin(session: Session, user_id: int, at: datetime) -> Optional[Checkin]:
    stmt = (
        select(Checkin)
        # 영수증 결제 시각은 분 단위라, 같은 분 안의 체크인도 인정한다.
        .where(Checkin.user_id == user_id, Checkin.at < at + timedelta(minutes=1),
               Checkin.at >= at - pb.AFTER_WINDOW)
        .order_by(Checkin.at.desc())
    )
    return session.exec(stmt).first()


def after_remaining(checkin: Optional[Checkin], now: datetime) -> Optional[timedelta]:
    if not checkin:
        return None
    left = checkin.at + pb.AFTER_WINDOW - now
    return left if left.total_seconds() > 0 else None


def in_post_event_window(event: Event, at: datetime) -> bool:
    # 결제 시각은 분 단위라, 행사가 끝난 그 분에 한 결제도 종료 후로 본다.
    end = event.end_at.replace(second=0, microsecond=0)
    return end <= at <= event.end_at + pb.POST_EVENT_WINDOW


def enabled_actions(store: Store) -> set[str]:
    return {k for k, on in (("reservation", store.opt_reservation), ("crew", store.opt_crew),
                            ("review", store.opt_review)) if on}


# ── 점수와 페이백률 ─────────────────────────────────────────
def store_scores(session: Session, store: Store, at: datetime, level: str | None = None,
                 all_sales: list[int] | None = None, event: Event | None = None) -> dict:
    """event: 기준 행사(관람 인증한 행사). 없으면 대표 행사(DDP)."""
    main = get_event(session)
    event = event or main
    if level is None:
        level, _ = congestion(session)
    if all_sales is None:
        all_sales = [s.quarterly_night_sales for s in session.exec(select(Store)).all()]
    a, pct = pb.score_a(store.quarterly_night_sales, all_sales)
    dist = pb.haversine_m(store.lat, store.lng, event.lat, event.lng)
    if event.demo:
        in_venue = store.id in venue_stores(session, event)[0]
    else:
        in_venue = dist <= event.radius_m
    # 실시간 혼잡도는 DDP 자료라 실시간 장소 반경은 늘 대표 행사 기준
    in_live = pb.haversine_m(store.lat, store.lng, main.lat, main.lng) <= pb.LIVE_PLACE_RADIUS_M
    post = in_venue and in_post_event_window(event, at)
    b, b_reason = pb.score_b(level, in_live, post)
    c, c_reason = pb.score_c(store.reservations, store.seats, store.vacancy)
    s = pb.score_s(a, b, c)
    full = store_full(store)
    if full:
        s = 0.0
    a_reason = (f"분기 야간 매출 약 {store.quarterly_night_sales / 10_000:,.0f}만 원, "
                f"시드 점포 {len(all_sales)}곳 중 백분위 {pct * 100:.0f} → A = 1 − {pct:.2f} = {a:.2f} "
                f"(출처: {store.sales_source}{', ' + store.sales_area if store.sales_area else ''})")
    return dict(a=a, b=b, c=c, s=s, pct=pct, a_reason=a_reason, b_reason=b_reason, c_reason=c_reason, full=full,
                dist_m=round(dist), in_venue=in_venue, in_live=in_live, post_event=post, level=level)


def rate_for_store(session: Session, store: Store, user_id: int, at: datetime,
                   actions_used: set[str] | None = None, level: str | None = None,
                   all_sales: list[int] | None = None):
    checkin = active_checkin(session, user_id, at)
    scores = store_scores(session, store, at, level, all_sales, event_of(session, checkin))
    after = bool(checkin) and scores["in_venue"]
    from app import rules
    linked = after and rules.is_linked(session, event_of(session, checkin))
    rate = pb.compute_rate(is_franchise=store.is_franchise, s=scores["s"], actions_used=actions_used,
                           actions_enabled=enabled_actions(store), after=after, promo_bp=promo_for(store, at),
                           linked=linked)
    return rate, scores, (checkin if after else None)


# ── 예산 ────────────────────────────────────────────────
def _approved_like(session: Session) -> list[Receipt]:
    """지급이 된 적 있는 영수증(승인·환불)."""
    return list(session.exec(select(Receipt).where(Receipt.status.in_(["approved", "refunded"]))).all())


def budget_spent_on(session: Session, day) -> int:
    return sum(r.bonus_siso + r.multi_bonus for r in _approved_like(session)
               if r.status == "approved" and r.decided_at and r.decided_at.date() == day)


def store_bonus_in_month(session: Session, store_id: int, at: datetime) -> int:
    return sum(r.bonus_siso for r in _approved_like(session)
               if r.status == "approved" and r.store_id == store_id and r.decided_at
               and (r.decided_at.year, r.decided_at.month) == (at.year, at.month))


def month_usage(session: Session, user_id: int, at: datetime) -> dict:
    """이번 달 결제 적립(영수증·시소 페이)과 그중 공공 지원분."""
    rs = [r for r in _approved_like(session) if r.status == "approved" and r.user_id == user_id and r.decided_at
          and (r.decided_at.year, r.decided_at.month) == (at.year, at.month)]
    earned, public = sum(r.siso for r in rs), sum(r.public_siso or 0 for r in rs)
    return dict(earned=earned, public=public, cap=pb.MONTH_USER_CAP, public_cap=pb.MONTH_PUBLIC_CAP,
                left=max(0, pb.MONTH_USER_CAP - earned), public_left=max(0, pb.MONTH_PUBLIC_CAP - public))


def daily_budget(session: Session) -> int:
    return int(get_setting(session, "daily_budget", "300000"))


# ── 영수증 ──────────────────────────────────────────────
def submit_receipt(session: Session, *, user_id: int, store: Store, amount: int, approval_no: str,
                   paid_at: datetime, photo_path: str | None = None, used_reservation: bool = False,
                   crew_size: int = 1, wrote_review: bool = False, commit: bool = True,
                   pay_method: str = "card") -> Receipt:
    if pay_method == "voucher":  # 공공 혜택 중복 방지
        raise SisoError("서울사랑상품권·달빛상품권으로 낸 금액은 적립되지 않아요(이미 공공 할인을 받은 결제예요).")
    approval_no = "".join(ch for ch in approval_no if ch.isalnum())
    if not approval_no:
        raise SisoError("승인번호를 입력해 주세요.")
    if amount <= 0:
        raise SisoError("결제 금액을 확인해 주세요.")
    dup = session.exec(select(Receipt).where(Receipt.approval_no == approval_no,
                                             Receipt.status != "rejected")).first()
    if dup:
        raise DuplicateApprovalError(f"승인번호 {approval_no}는 이미 제출된 영수증이에요. 같은 승인번호는 한 번만 적립돼요.")
    used = set()
    if used_reservation:
        used.add("reservation")
    if crew_size >= pb.CREW_MIN:
        used.add("crew")
    if wrote_review:
        used.add("review")
    rate, scores, checkin = rate_for_store(session, store, user_id, paid_at, used)
    receipt = Receipt(
        user_id=user_id, store_id=store.id, amount=amount, approval_no=approval_no, paid_at=paid_at,
        photo_path=photo_path, used_reservation=used_reservation, crew_size=crew_size,
        wrote_review=wrote_review, after_applied=rate.after_bp > 0,
        checkin_id=checkin.id if checkin else None,
        breakdown_json=json.dumps(rate.to_dict(), ensure_ascii=False),
        scores_json=json.dumps(scores, ensure_ascii=False), rate_bp=rate.total_bp,
    )
    session.add(receipt)
    session.flush()
    log_step(session, user_id, "receipt_submit", f"영수증 #{receipt.id} {store.name} {amount:,}원", commit=commit)
    return receipt


def breakdown_of(receipt: Receipt) -> pb.RateBreakdown:
    return pb.RateBreakdown(**json.loads(receipt.breakdown_json))


def approve_receipt(session: Session, receipt: Receipt, now: datetime | None = None, *,
                    commit: bool = True) -> Receipt:
    if receipt.status != "pending":
        raise SisoError("대기 중인 영수증만 승인할 수 있어요.")
    now = now or datetime.now()
    store = session.get(Store, receipt.store_id)
    user = session.get(User, receipt.user_id)
    rate = breakdown_of(receipt)
    budget_left = daily_budget(session) - budget_spent_on(session, now.date())
    cap_left = store.monthly_bonus_cap - store_bonus_in_month(session, store.id, now)
    p = pb.payout(receipt.amount, rate, budget_left, cap_left)
    # 1인 월 한도: 공공 지원분 2.5만 원까지, 합계 5만 시소까지. 공공 한도를 다 쓰면 가게 부담분만 적립.
    if p.base_only_reason:
        store_part = pb.siso_for(receipt.amount, min(pb.STORE_BASE_BP, rate.base_bp))
    else:
        store_part = pb.siso_for(receipt.amount, rate.store_bp)
    public_part = p.siso - store_part
    used = month_usage(session, user.id, now)
    public_ok = max(0, min(public_part, pb.MONTH_PUBLIC_CAP - used["public"]))
    total = max(0, min(store_part + public_ok, pb.MONTH_USER_CAP - used["earned"]))
    reason = p.base_only_reason
    if store_part + public_ok > total:
        reason = f"이번 달 적립 한도 {pb.MONTH_USER_CAP:,}시소에 닿아 {total:,}시소만 적립"
    elif public_ok < public_part:
        reason = f"이번 달 공공 지원 한도 {pb.MONTH_PUBLIC_CAP:,}원을 다 써서 가게 부담분 위주로 적립"
    public_ok = min(public_ok, total)
    receipt.public_siso = public_ok
    p = pb.Payout(total, min(p.base_siso, total), max(0, total - min(p.base_siso, total)), reason)
    receipt.siso, receipt.bonus_siso, receipt.base_only_reason = p.siso, p.bonus_siso, p.base_only_reason
    receipt.status, receipt.decided_at = "approved", now
    user.balance += p.siso
    pct = pb.RateBreakdown.pct(rate.base_bp if p.base_only_reason and "기본" in p.base_only_reason else rate.total_bp)
    session.add(Ledger(user_id=user.id, kind="earn", amount=p.siso, receipt_id=receipt.id, store_id=store.id,
                       memo=f"{store.name} {receipt.amount:,}원 × {pct} 적립", at=now))
    session.add_all([receipt, user])
    session.flush()

    # 애프터 이벤트: 같은 애프터 시간(같은 체크인) 안에 2곳 이상 결제하면 1,000시소 추가(1회)
    if receipt.after_applied and receipt.checkin_id and not p.base_only_reason:
        same = session.exec(select(Receipt).where(Receipt.checkin_id == receipt.checkin_id,
                                                  Receipt.user_id == user.id)).all()
        stores_paid = {r.store_id for r in same if r.status == "approved" and r.after_applied}
        already = any(r.multi_bonus > 0 for r in same)
        left = daily_budget(session) - budget_spent_on(session, now.date())
        if len(stores_paid) >= 2 and not already and left >= pb.MULTI_STORE_BONUS:
            receipt.multi_bonus = pb.MULTI_STORE_BONUS
            user.balance += pb.MULTI_STORE_BONUS
            session.add(Ledger(user_id=user.id, kind="bonus", amount=pb.MULTI_STORE_BONUS, receipt_id=receipt.id,
                               store_id=store.id, memo="애프터 이벤트 2곳 이상 결제 보너스", at=now))
            session.add_all([receipt, user])
    log_step(session, user.id, "earn", f"영수증 #{receipt.id} {receipt.siso + receipt.multi_bonus:,}시소",
             commit=commit)
    return receipt


def reject_receipt(session: Session, receipt: Receipt) -> Receipt:
    if receipt.status != "pending":
        raise SisoError("대기 중인 영수증만 거절할 수 있어요.")
    receipt.status, receipt.decided_at = "rejected", datetime.now()
    session.add(receipt)
    session.commit()
    return receipt


def refund_receipt(session: Session, receipt: Receipt, *, commit: bool = True) -> Receipt:
    """결제 취소(환불) 시 지급한 시소(보너스 포함)를 회수한다."""
    if receipt.status != "approved":
        raise SisoError("승인된 영수증만 환불 처리할 수 있어요.")
    user = session.get(User, receipt.user_id)
    store = session.get(Store, receipt.store_id)
    amount = receipt.siso + receipt.multi_bonus
    user.balance -= amount
    receipt.status = "refunded"
    session.add(Ledger(user_id=user.id, kind="clawback", amount=-amount, receipt_id=receipt.id, store_id=store.id,
                       memo=f"{store.name} 결제 취소로 회수"))
    session.add_all([receipt, user])
    if commit:
        session.commit()
    return receipt


# ── 시소 사용 ────────────────────────────────────────────
def use_coupon(session: Session, user: User, store: Store, amount: int) -> Ledger:
    if amount <= 0:
        raise SisoError("사용할 시소를 확인해 주세요.")
    if amount > user.balance:
        raise SisoError("잔액이 부족해요.")
    user.balance -= amount
    entry = Ledger(user_id=user.id, kind="use", amount=-amount, store_id=store.id,
                   memo=f"{store.name} 할인권 {amount:,}원 사용. 할인분은 SISO 정산 계정이 점포에 보전")
    session.add_all([user, entry])
    session.commit()
    log_step(session, user.id, "use", f"{store.name} {amount:,}시소")
    return entry


# ── 대시보드 집계 ────────────────────────────────────────
def funnel(session: Session) -> list[dict]:
    logs = session.exec(select(StepLog).order_by(StepLog.at)).all()
    rows = []
    for key, label in STEPS:
        mine = [l for l in logs if l.step == key]
        rows.append(dict(step=key, label=label, users=len({l.user_id for l in mine}), events=len(mine),
                         first=mine[0].at if mine else None, last=mine[-1].at if mine else None))
    return rows
