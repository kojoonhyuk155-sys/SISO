"""시소 페이 · 가게 크레딧 쿠폰 · 사장님 카운터 결제.

모두 시연용 모의 결제다. 실제 PG·카드사·간편결제 API를 부르지 않고, 돈은 오가지 않는다.
카드는 카드사·별칭·끝 4자리만 받는다(전체 번호·유효기간·CVC·비밀번호는 받지도 두지도 않는다).

규칙(가안)
- 결제 코드는 12자리 숫자, 일회용, 3분 뒤 만료. 같은 코드는 한 번만 승인된다.
- 쿠폰은 만든 가게에서만 쓴다. 만들 때는 잔액에서 '예약'만 하고, 가게가 승인할 때 시소가 빠진다.
- 시소 페이: '시소 먼저 쓰기'가 켜져 있으면 쓸 수 있는 시소를 먼저 쓰고, 모자란 금액은 대표 카드(모의)로 낸다.
- 페이백은 카드(모의)로 낸 금액에만 붙는다. 시소로 낸 부분에는 안 붙는다. 영수증 인증 없이 자동 적립.
- 결제 취소하면 시소와 카드(모의) 금액을 되돌리고, 그 결제로 받은 페이백은 회수한다.
"""
from __future__ import annotations

import json
import secrets
from datetime import datetime, timedelta

from sqlalchemy import or_
from sqlmodel import Session, select

from app import services as sv
from app.db import get_setting, set_setting
from app.models import (Coupon, CounterOrder, Ledger, PayCard, PayCode, Payment, Receipt, Reservation, Store, User,
                        Waiting)

CODE_TTL = timedelta(minutes=3)
CARD_COMPANIES = ("신한카드", "삼성카드", "현대카드", "KB국민카드", "롯데카드", "하나카드", "우리카드", "NH농협카드", "BC카드")
COUPON_AMOUNTS = (1000, 3000, 5000)
WAIT_MIN_PER_TEAM = 10  # 웨이팅 예상 대기: 앞 팀 1팀당 10분(가안)
DEMO_NOTE = "시연용 모의 결제 · 실제 돈이 나가지 않아요"
MEMO_PAY, MEMO_COUPON, MEMO_CANCEL = "시소 페이(모의)", "쿠폰 사용(모의)", "결제 취소(모의)"
METHOD_LABELS = {"siso_pay": "시소 페이", "coupon": "시소 쿠폰", "card": "카드(모의)", "cash": "현금"}


class PayError(sv.SisoError):
    pass


# ── 잔액 ────────────────────────────────────────────────
def held(session: Session, user_id: int) -> int:
    """쿠폰으로 예약해 둔 시소."""
    return sum(c.amount for c in session.exec(select(Coupon).where(Coupon.user_id == user_id,
                                                                   Coupon.status == "active")).all())


def available(session: Session, user: User) -> int:
    return max(0, user.balance - held(session, user.id))


def siso_first(session: Session, user_id: int) -> bool:
    return get_setting(session, f"siso_first:{user_id}", "1") == "1"


def set_siso_first(session: Session, user_id: int, on: bool) -> None:
    set_setting(session, f"siso_first:{user_id}", "1" if on else "0")


# ── 카드(모의) ───────────────────────────────────────────
def cards(session: Session, user_id: int) -> list[PayCard]:
    return list(session.exec(select(PayCard).where(PayCard.user_id == user_id).order_by(PayCard.id)).all())


def default_card(session: Session, user_id: int) -> PayCard | None:
    cs = cards(session, user_id)
    return next((c for c in cs if c.is_default), cs[0] if cs else None)


def add_card(session: Session, user: User, company: str, nickname: str, last4: str) -> PayCard:
    last4 = (last4 or "").strip()
    if company not in CARD_COMPANIES:
        raise PayError("카드사를 골라 주세요.")
    if len(last4) != 4 or not last4.isdigit():
        raise PayError("카드 끝 4자리 숫자만 넣어 주세요. 전체 번호는 받지 않아요.")
    first = not cards(session, user.id)
    c = PayCard(user_id=user.id, company=company, nickname=(nickname or "").strip()[:20] or company, last4=last4,
                is_default=first)
    session.add(c)
    session.commit()
    session.refresh(c)
    return c


def set_default_card(session: Session, user: User, card_id: int) -> None:
    for c in cards(session, user.id):
        c.is_default = c.id == card_id
        session.add(c)
    session.commit()


def delete_card(session: Session, user: User, card_id: int) -> None:
    c = session.get(PayCard, card_id)
    if not c or c.user_id != user.id:
        raise PayError("카드를 찾을 수 없어요.")
    was_default = c.is_default
    session.delete(c)
    session.commit()
    rest = cards(session, user.id)
    if was_default and rest:
        set_default_card(session, user, rest[0].id)


def card_label(c: PayCard | None) -> str:
    return f"{c.company} ****{c.last4}" if c else ""


# ── 쿠폰 ────────────────────────────────────────────────
def coupons(session: Session, user_id: int, active_only: bool = False) -> list[Coupon]:
    q = select(Coupon).where(Coupon.user_id == user_id)
    if active_only:
        q = q.where(Coupon.status == "active")
    return list(session.exec(q.order_by(Coupon.id.desc())).all())


def create_coupon(session: Session, user: User, store: Store, amount: int) -> Coupon:
    if amount < 100 or amount > 1_000_000:
        raise PayError("쿠폰 금액을 확인해 주세요(100시소 이상).")
    if amount > available(session, user):
        raise PayError(f"쓸 수 있는 시소가 {available(session, user):,}이라 {amount:,}시소 쿠폰을 만들 수 없어요.")
    c = Coupon(user_id=user.id, store_id=store.id, amount=amount)
    session.add(c)
    session.commit()
    session.refresh(c)
    sv.log_step(session, user.id, "use", f"{store.name} 쿠폰 {amount:,}시소 만들기")
    return c


def cancel_coupon(session: Session, user: User, coupon_id: int) -> Coupon:
    c = session.get(Coupon, coupon_id)
    if not c or c.user_id != user.id or c.status != "active":
        raise PayError("쓸 수 있는 쿠폰이 아니에요.")
    c.status = "cancelled"
    for pc in session.exec(select(PayCode).where(PayCode.coupon_id == c.id, PayCode.used_at == None)).all():  # noqa: E711
        pc.expires_at = datetime.now()
        session.add(pc)
    session.add(c)
    session.commit()
    return c


# ── 일회용 코드 ──────────────────────────────────────────
def _new_code(session: Session) -> str:
    while True:
        code = f"{secrets.randbelow(10**12):012d}"
        if code[0] != "0" and not session.exec(select(PayCode).where(PayCode.code == code)).first():
            return code


def open_code(session: Session, user: User, kind: str, coupon_id: int | None = None,
              now: datetime | None = None) -> PayCode:
    now = now or datetime.now()
    if kind == "coupon":
        c = session.get(Coupon, coupon_id or 0)
        if not c or c.user_id != user.id or c.status != "active":
            raise PayError("쓸 수 있는 쿠폰이 아니에요.")
    elif kind != "pay":
        raise PayError("알 수 없는 코드 종류예요.")
    # 같은 용도의 이전 코드는 바로 만료(화면에 하나만 살아 있게)
    q = select(PayCode).where(PayCode.user_id == user.id, PayCode.kind == kind, PayCode.used_at == None,  # noqa: E711
                              PayCode.expires_at > now)
    if kind == "coupon":
        q = q.where(PayCode.coupon_id == coupon_id)
    for old in session.exec(q).all():
        old.expires_at = now
        session.add(old)
    pc = PayCode(code=_new_code(session), kind=kind, user_id=user.id, coupon_id=coupon_id if kind == "coupon" else None,
                 created_at=now, expires_at=now + CODE_TTL)
    session.add(pc)
    session.commit()
    session.refresh(pc)
    return pc


def code_status(session: Session, user: User, code: str, now: datetime | None = None) -> dict:
    """이용자 화면이 주기적으로 묻는 코드 상태(결제되면 결과를 보여 준다)."""
    now = now or datetime.now()
    pc = session.exec(select(PayCode).where(PayCode.code == code, PayCode.user_id == user.id)).first()
    if not pc:
        return dict(state="unknown")
    if pc.used_at and pc.payment_id:
        p = session.get(Payment, pc.payment_id)
        st = session.get(Store, p.store_id)
        r = session.get(Receipt, p.receipt_id) if p.receipt_id else None
        return dict(state="paid", store=st.name, amount=p.amount, siso=p.siso, card=p.card, card_label=p.card_label,
                    payback=(r.siso + r.multi_bonus) if r and r.status == "approved" else 0,
                    cancelled=p.status == "cancelled", at=p.created_at.strftime("%H:%M"))
    left = int((pc.expires_at - now).total_seconds())
    return dict(state="expired" if left <= 0 else "open", left=max(0, left))


def _find_code(session: Session, code: str, now: datetime) -> PayCode:
    code = "".join(ch for ch in (code or "") if ch.isdigit())
    pc = session.exec(select(PayCode).where(PayCode.code == code)).first() if len(code) == 12 else None
    if not pc:
        raise PayError("없는 코드예요. 숫자 12자리를 다시 확인해 주세요.")
    if pc.used_at:
        raise PayError("이미 사용한 코드예요. 손님 화면에서 새 코드를 열어 달라고 해 주세요.")
    if pc.expires_at <= now:
        raise PayError("3분이 지나 만료된 코드예요. 손님 화면에서 새로고침해 달라고 해 주세요.")
    return pc


# ── 카운터: 미리 보기 · 승인 ─────────────────────────────
def preview(session: Session, store: Store, code: str, due: int, now: datetime | None = None) -> dict:
    """스캔한 코드로 결제하면 어떻게 나뉘는지 미리 계산한다(아직 아무것도 빼지 않는다)."""
    now = now or datetime.now()
    if due <= 0:
        raise PayError("남은 결제 금액이 없어요.")
    pc = _find_code(session, code, now)
    user = session.get(User, pc.user_id)
    if pc.kind == "coupon":
        c = session.get(Coupon, pc.coupon_id)
        if not c or c.status != "active":
            raise PayError("이미 쓰였거나 취소된 쿠폰이에요.")
        if c.store_id != store.id:
            other = session.get(Store, c.store_id)
            raise PayError(f"이 쿠폰은 {other.name if other else '다른 가게'} 전용이에요. 이 가게에서는 쓸 수 없어요.")
        if user.balance < min(c.amount, due):
            raise PayError("손님 시소 잔액이 모자라 쿠폰을 쓸 수 없어요.")
        siso = min(c.amount, due)
        return dict(kind="coupon", code=pc.code, user=user.name, siso=siso, card=0, card_label="",
                    coupon_amount=c.amount, left=due - siso, due=due)
    use_siso = siso_first(session, user.id)
    siso = min(available(session, user), due) if use_siso else 0
    card_amt = due - siso
    card = default_card(session, user.id)
    if card_amt > 0 and not card:
        raise PayError(f"손님 시소가 {siso:,}뿐인데 등록된 결제 카드(모의)가 없어요. "
                       "모자란 금액은 다른 수단으로 받거나, 손님이 카드를 등록한 뒤 다시 찍어 주세요.")
    return dict(kind="pay", code=pc.code, user=user.name, siso=siso, card=card_amt, card_label=card_label(card),
                siso_first=use_siso, left=0, due=due)


def order_due(order: CounterOrder) -> int:
    return max(0, order.total - order.paid)


def _apply_to_order(session: Session, order: CounterOrder, amount: int) -> None:
    order.paid += amount
    if order.paid >= order.total:
        order.status = "paid"
    session.add(order)


def checkout_orders(session: Session, store: Store, order_id: int, table: str = "") -> list[CounterOrder]:
    if table:
        orders = list(session.exec(select(CounterOrder).where(
            CounterOrder.store_id == store.id, CounterOrder.table_no == table,
            CounterOrder.status.in_(("cooking", "served")), CounterOrder.total > CounterOrder.paid,
        ).order_by(CounterOrder.id)).all())
    else:
        order = session.get(CounterOrder, order_id) if order_id else None
        orders = [order] if order and order.store_id == store.id and order.status in ("cooking", "served") else []
    if not orders:
        raise PayError("결제할 주문이 없어요.")
    return orders


def checkout_due(orders: list[CounterOrder], expected_due: int | None) -> int:
    due = sum(order_due(order) for order in orders)
    if expected_due is not None and due != expected_due:
        raise PayError("받을 금액이 바뀌었어요. 새 금액을 확인하고 다시 결제해 주세요.")
    return due


def _apply_payment(session: Session, pay: Payment, orders: list[CounterOrder]) -> None:
    allocations = []
    remaining = pay.amount
    for order in orders:
        applied = min(remaining, order_due(order))
        if not applied:
            break
        _apply_to_order(session, order, applied)
        allocations.append([order.id, applied])
        remaining -= applied
    if len(orders) > 1:
        pay.order_allocations = json.dumps(allocations)


def approve_code(session: Session, store: Store, order: CounterOrder, code: str,
                 now: datetime | None = None, *, orders: list[CounterOrder] | None = None,
                 expected_due: int | None = None) -> Payment:
    """사장님이 '승인'을 누르면 결제한다. 같은 코드는 두 번 승인되지 않는다."""
    now = now or datetime.now()
    if order.store_id != store.id or order.status in ("paid", "cancelled"):
        raise PayError("결제할 수 있는 주문이 아니에요.")
    orders = orders or [order]
    pv = preview(session, store, code, checkout_due(orders, expected_due), now)
    pc = _find_code(session, code, now)
    user = session.get(User, pc.user_id)
    pay = Payment(store_id=store.id, order_id=order.id, method="coupon" if pv["kind"] == "coupon" else "siso_pay",
                  amount=pv["siso"] + pv["card"], siso=pv["siso"], card=pv["card"], card_label=pv["card_label"],
                  user_id=user.id, coupon_id=pc.coupon_id, created_at=now)
    session.add(pay)
    session.flush()
    pc.used_at, pc.payment_id = now, pay.id
    if pv["siso"]:
        user.balance -= pv["siso"]
        memo = MEMO_COUPON if pv["kind"] == "coupon" else MEMO_PAY
        session.add(Ledger(user_id=user.id, kind="use", amount=-pv["siso"], store_id=store.id, at=now,
                           memo=f"{memo} {store.name} {pv['siso']:,}시소"))
    if pv["kind"] == "coupon":
        c = session.get(Coupon, pc.coupon_id)
        c.status, c.used_at, c.payment_id = "used", now, pay.id
        session.add(c)
    _apply_payment(session, pay, orders)
    session.add_all([pc, user])
    sv.log_step(session, user.id, "use", f"{store.name} {METHOD_LABELS[pay.method]} {pay.amount:,}원", commit=False)
    if pay.card > 0:  # 카드(모의)로 낸 금액에만 페이백: 영수증 인증 없이 자동 적립
        r = sv.submit_receipt(session, user_id=user.id, store=store, amount=pay.card,
                              approval_no=f"SISOPAY{pay.id:08d}", paid_at=now, commit=False)
        r = sv.approve_receipt(session, r, now, commit=False)
        pay.receipt_id = r.id
    session.commit()
    session.refresh(pay)
    return pay


def pay_other(session: Session, store: Store, order: CounterOrder, method: str, amount: int | None = None,
              now: datetime | None = None, *, orders: list[CounterOrder] | None = None,
              expected_due: int | None = None) -> Payment:
    """카드(모의)·현금. 금액을 비우면 남은 금액 전부."""
    now = now or datetime.now()
    if method not in ("card", "cash"):
        raise PayError("결제수단을 골라 주세요.")
    if order.store_id != store.id or order.status in ("paid", "cancelled"):
        raise PayError("결제할 수 있는 주문이 아니에요.")
    orders = orders or [order]
    due = checkout_due(orders, expected_due)
    amount = due if not amount else min(amount, due)
    if amount <= 0:
        raise PayError("남은 결제 금액이 없어요.")
    pay = Payment(store_id=store.id, order_id=order.id, method=method, amount=amount,
                  card=amount if method == "card" else 0, card_label="가게 단말기(모의)" if method == "card" else "",
                  created_at=now)
    session.add(pay)
    _apply_payment(session, pay, orders)
    session.commit()
    session.refresh(pay)
    return pay


def cancel_payment(session: Session, store: Store, payment_id: int, now: datetime | None = None) -> Payment:
    """결제 취소(모의): 시소·카드 금액을 되돌리고, 그 결제로 받은 페이백은 회수한다."""
    now = now or datetime.now()
    p = session.get(Payment, payment_id)
    if not p or p.store_id != store.id or p.status != "paid":
        raise PayError("취소할 수 있는 결제가 아니에요.")
    if p.receipt_id:
        r = session.get(Receipt, p.receipt_id)
        if r and r.status == "approved":
            sv.refund_receipt(session, r, commit=False)
    user = session.get(User, p.user_id) if p.user_id else None
    if user and p.siso:
        user.balance += p.siso
        session.add(user)
        session.add(Ledger(user_id=user.id, kind="use", amount=p.siso, store_id=store.id, at=now,
                           memo=f"{MEMO_CANCEL} {store.name} {p.siso:,}시소 되돌림"
                                + (f" · {p.card_label} {p.card:,}원 취소" if p.card else "")))
    if p.coupon_id:
        c = session.get(Coupon, p.coupon_id)
        if c:
            c.status = "cancelled"  # 쿠폰은 다시 쓰지 않고, 시소는 잔액으로 돌아간다
            session.add(c)
    p.status, p.cancelled_at = "cancelled", now
    allocations = json.loads(p.order_allocations or "[]")
    if not allocations and p.order_id:
        allocations = [(p.order_id, p.amount)]
    for order_id, amount in allocations:
        o = session.get(CounterOrder, order_id)
        if o:
            o.paid = max(0, o.paid - amount)
            if o.status == "paid":
                o.status = "served"
            session.add(o)
    session.add(p)
    session.commit()
    session.refresh(p)
    return p


# ── 카운터: 메뉴 · 주문 · 웨이팅 · 예약 ─────────────────────
MENUS = {  # 업종별 일반 메뉴(가상). 실제 상호·메뉴가 아니다.
    "주점": [("모둠전", 18000), ("계란말이", 12000), ("골뱅이무침", 19000), ("어묵탕", 15000), ("감자튀김", 9000),
            ("소주", 5000), ("맥주", 5000), ("막걸리", 6000), ("음료", 2000)],
    "음식점": [("김치찌개", 9000), ("된장찌개", 9000), ("제육볶음", 11000), ("비빔밥", 9000), ("잔치국수", 7000),
             ("김밥", 4000), ("공깃밥", 1000), ("음료", 2000)],
    "카페": [("아메리카노", 4000), ("카페라테", 4800), ("바닐라라테", 5300), ("자몽에이드", 5500), ("허브티", 4500),
           ("치즈케이크", 6000), ("크로플", 5500)],
}


def menu_for(store: Store) -> list[dict]:
    return [dict(id=i, name=n, price=p) for i, (n, p) in enumerate(MENUS.get(store.category, MENUS["음식점"]))]


def tables_for(store: Store) -> list[str]:
    return [f"T{i}" for i in range(1, max(4, min(12, store.seats // 4)) + 1)]


def order_items(o: CounterOrder) -> list[dict]:
    return json.loads(o.items_json or "[]")


def create_order(session: Session, store: Store, table_no: str, qty: dict[int, int]) -> CounterOrder:
    if table_no not in tables_for(store):
        raise PayError("주문할 테이블을 선택해 주세요.")
    menu = {m["id"]: m for m in menu_for(store)}
    items = [dict(name=menu[i]["name"], price=menu[i]["price"], qty=q) for i, q in qty.items() if i in menu and q > 0]
    if not items:
        raise PayError("메뉴를 하나 이상 담아 주세요.")
    o = CounterOrder(store_id=store.id, table_no=table_no, items_json=json.dumps(items, ensure_ascii=False),
                     total=sum(x["price"] * x["qty"] for x in items))
    session.add(o)
    session.commit()
    session.refresh(o)
    return o


def create_direct(session: Session, store: Store, amount: int) -> CounterOrder:
    if amount <= 0:
        raise PayError("결제할 금액을 넣어 주세요.")
    o = CounterOrder(store_id=store.id, table_no="직접 입력", status="served",
                     items_json=json.dumps([dict(name="직접 입력 금액", price=amount, qty=1)], ensure_ascii=False),
                     total=amount)
    session.add(o)
    session.commit()
    session.refresh(o)
    return o


def counter_orders(session: Session, store_id: int, now: datetime) -> list[CounterOrder]:
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    return list(session.exec(select(CounterOrder).where(CounterOrder.store_id == store_id,
                                                        or_(CounterOrder.created_at >= start,
                                                            CounterOrder.status.in_(("cooking", "served"))))
                             .order_by(CounterOrder.id.desc())).all())


def today_payments(session: Session, store_id: int, now: datetime) -> list[Payment]:
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    return list(session.exec(select(Payment).where(Payment.store_id == store_id, Payment.created_at >= start)
                             .order_by(Payment.id.desc())).all())


def add_waiting(session: Session, store: Store, nickname: str, party_size: int, now: datetime) -> Waiting:
    nickname = (nickname or "").strip()[:20]
    if not nickname:
        raise PayError("별명을 넣어 주세요.")
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    n = len(session.exec(select(Waiting.id).where(Waiting.store_id == store.id, Waiting.created_at >= start)).all())
    w = Waiting(store_id=store.id, number=n + 1, nickname=nickname, party_size=max(1, min(20, party_size)),
                created_at=now)
    session.add(w)
    session.commit()
    session.refresh(w)
    return w


def waiting_list(session: Session, store_id: int, now: datetime) -> list[dict]:
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    ws = session.exec(select(Waiting).where(Waiting.store_id == store_id, Waiting.created_at >= start)
                      .order_by(Waiting.number)).all()
    out, ahead = [], 0
    for w in ws:
        live = w.status in ("waiting", "called")
        out.append(dict(w=w, eta=ahead * WAIT_MIN_PER_TEAM if live else None))
        ahead += 1 if live else 0
    return out


def set_waiting(session: Session, store: Store, wid: int, status: str, now: datetime) -> Waiting:
    w = session.get(Waiting, wid)
    if not w or w.store_id != store.id or status not in ("called", "seated", "cancelled"):
        raise PayError("웨이팅을 찾을 수 없어요.")
    w.status = status
    if status == "called":
        w.called_at = now
    session.add(w)
    session.commit()
    return w


def set_reservation(session: Session, store: Store, rid: int, status: str) -> Reservation:
    r = session.get(Reservation, rid)
    if not r or r.store_id != store.id or status not in ("visited", "noshow", "cancelled", "booked"):
        raise PayError("예약을 찾을 수 없어요.")
    r.status = status
    session.add(r)
    session.commit()
    return r


def seats_left(session: Session, store: Store, now: datetime, reservations: list[Reservation]) -> int:
    """빈 좌석(추정, 가안) = 좌석 − 오늘 도착한 예약 인원 − 입장한 웨이팅 인원."""
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    seated_w = sum(w.party_size for w in session.exec(select(Waiting).where(
        Waiting.store_id == store.id, Waiting.created_at >= start, Waiting.status == "seated")).all())
    arrived = sum(r.party_size for r in reservations if r.status == "visited")
    return max(0, store.seats - arrived - seated_w)
