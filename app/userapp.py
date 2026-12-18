"""이용자 앱 확장: 이벤트·문화행사, 야경명소 방문 적립, 예약·리뷰, 시소 유효기간, 내 활동."""
from __future__ import annotations

import json
from datetime import datetime, timedelta
from functools import lru_cache
from pathlib import Path
from typing import Optional

from sqlmodel import Session, select

from app import payback as pb
from app import services as sv
from app.models import Checkin, Ledger, Payment, Receipt, Reservation, Review, SpotVisit, StepLog, Store, User

DERIVED = Path(__file__).resolve().parents[1] / "data" / "derived"
EARN_KINDS = ("earn", "bonus", "spot", "visit")


# ── 정적 자료 ──────────────────────────────────────────────
@lru_cache(maxsize=1)
def spots() -> list[dict]:
    p = DERIVED / "night_spots.json"
    return json.loads(p.read_text(encoding="utf-8"))["spots"] if p.exists() else []


def spot(spot_id: int) -> Optional[dict]:
    return next((s for s in spots() if s["id"] == spot_id), None)


def spot_qr(spot_id: int) -> str:
    return f"SISO-SPOT-{spot_id:02d}"


@lru_cache(maxsize=1)
def _events_file() -> list[dict]:
    p = DERIVED / "events_seoul.json"
    return json.loads(p.read_text(encoding="utf-8"))["events"] if p.exists() else []


def events_near(lat: float, lng: float, radius_m: float, today: str, limit: int = 30) -> list[dict]:
    """좌표가 있는 서울 문화행사 중 진행·예정이고 반경 안인 것(가까운 순이 아니라 시작일 순)."""
    rows = []
    for e in _events_file():
        if e["end"] < today:
            continue
        d = pb.haversine_m(lat, lng, e["lat"], e["lng"])
        if d <= radius_m:
            rows.append(dict(e, dist_m=round(d), ongoing=e["start"] <= today))
    rows.sort(key=lambda e: (not e["ongoing"], e["start"], e["end"]))
    return rows[:limit]


def events_all(today: str) -> list[dict]:
    return [e for e in _events_file() if e["end"] >= today]


# ── 애프터 이벤트 진행 상황 ─────────────────────────────────
def after_progress(session: Session, user: User, now: datetime) -> dict:
    checkin = sv.active_checkin(session, user.id, now)
    if not checkin:
        return dict(active=False, paid=0, need=2, bonus_done=False)
    rs = session.exec(select(Receipt).where(Receipt.checkin_id == checkin.id, Receipt.user_id == user.id,
                                            Receipt.status.in_(["pending", "approved"]))).all()
    paid = len({r.store_id for r in rs if r.after_applied})
    return dict(active=True, paid=min(paid, 2), need=2, bonus_done=any(r.multi_bonus for r in rs),
                left=sv.after_remaining(checkin, now), checkin=checkin)


# ── 야경명소 방문 적립 ──────────────────────────────────────
def spot_visits_today(session: Session, user_id: int, now: datetime) -> list[SpotVisit]:
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    return list(session.exec(select(SpotVisit).where(SpotVisit.user_id == user_id, SpotVisit.at >= start)
                             .order_by(SpotVisit.at)).all())


def visit_spot(session: Session, user: User, spot_id: int, qr: str, lat: float, lng: float,
               demo: bool, now: datetime | None = None) -> SpotVisit:
    now = now or datetime.now()
    s = spot(spot_id)
    if not s:
        raise sv.SisoError("명소를 찾을 수 없어요.")
    if qr.strip() != spot_qr(spot_id):
        raise sv.SisoError("이 명소의 현장 QR이 아니에요. 다시 스캔해 주세요.")
    if demo:
        lat, lng = s["lat"], s["lng"]
    d = pb.haversine_m(lat, lng, s["lat"], s["lng"])
    if d > pb.SPOT_RADIUS_M:
        raise sv.SisoError(f"명소에서 약 {d:,.0f}m 떨어져 있어요. {pb.SPOT_RADIUS_M}m 안에서 인증해 주세요.")
    today = spot_visits_today(session, user.id, now)
    if any(v.spot_id == spot_id for v in today):
        raise sv.SisoError("오늘 이미 적립한 명소예요.")
    if len(today) >= pb.SPOT_DAILY_MAX:
        raise sv.SisoError(f"명소 적립은 하루 {pb.SPOT_DAILY_MAX}곳까지예요. 내일 다시 와 주세요.")
    v = SpotVisit(user_id=user.id, spot_id=spot_id, spot_name=s["name"], lat=lat, lng=lng, demo_location=demo,
                  siso=pb.SPOT_SISO, at=now)
    user.balance += pb.SPOT_SISO
    session.add_all([v, user, Ledger(user_id=user.id, kind="spot", amount=pb.SPOT_SISO, at=now,
                                     memo=f"야경명소 방문 적립 · {s['name']}")])
    session.commit()
    session.refresh(v)
    sv.log_step(session, user.id, "spot", s["name"])
    return v


def stores_near(session: Session, lat: float, lng: float, radius_m: float, user_id: int, now: datetime,
                n: int = 3) -> list[dict]:
    """반경 안 제휴점을 페이백률(저수요) 높은 순으로. 없으면 가장 가까운 곳."""
    level, _ = sv.congestion(session)
    sales = [s.quarterly_night_sales for s in session.exec(select(Store)).all()]
    rows = []
    for st in session.exec(select(Store)).all():
        d = pb.haversine_m(lat, lng, st.lat, st.lng)
        rate, scores, _ = sv.rate_for_store(session, st, user_id, now, set(), level, sales)
        rows.append(dict(store=st, dist_m=round(d), rate_bp=rate.total_bp, s=scores["s"]))
    inside = [r for r in rows if r["dist_m"] <= radius_m]
    if inside:
        return sorted(inside, key=lambda r: -r["rate_bp"])[:n]
    return sorted(rows, key=lambda r: r["dist_m"])[:n]


# ── 예약·리뷰 ──────────────────────────────────────────────
def reserve(session: Session, user: User, store: Store, party_size: int, visit_at: datetime) -> Reservation:
    if not 1 <= party_size <= pb.RESERVATION_MAX_PARTY:
        raise sv.SisoError(f"인원은 1~{pb.RESERVATION_MAX_PARTY}명으로 골라 주세요.")
    if visit_at < datetime.now() - timedelta(minutes=5):
        raise sv.SisoError("지난 시각으로는 예약할 수 없어요.")
    r = Reservation(user_id=user.id, store_id=store.id, party_size=party_size, visit_at=visit_at)
    session.add(r)
    session.commit()
    session.refresh(r)
    sv.log_step(session, user.id, "reserve", f"{store.name} {party_size}명 {visit_at:%H:%M}")
    return r


def my_reservation_today(session: Session, user_id: int, store_id: int, now: datetime) -> Optional[Reservation]:
    start = now.replace(hour=0, minute=0, second=0, microsecond=0)
    return session.exec(select(Reservation).where(Reservation.user_id == user_id, Reservation.store_id == store_id,
                                                  Reservation.status == "booked", Reservation.visit_at >= start,
                                                  Reservation.visit_at < start + timedelta(days=1))
                        .order_by(Reservation.visit_at)).first()


def store_reservations(session: Session, store_id: int, day: datetime) -> list[Reservation]:
    start = day.replace(hour=0, minute=0, second=0, microsecond=0)
    return list(session.exec(select(Reservation).where(Reservation.store_id == store_id,
                                                       Reservation.visit_at >= start,
                                                       Reservation.visit_at < start + timedelta(days=1))
                             .order_by(Reservation.visit_at)).all())


def add_review(session: Session, user: User, store: Store, rating: int, text: str) -> Review:
    text = (text or "").strip()[:300]
    if not text:
        raise sv.SisoError("리뷰 내용을 적어 주세요.")
    paid = session.exec(select(Receipt).where(Receipt.user_id == user.id, Receipt.store_id == store.id,
                                              Receipt.status.in_(["pending", "approved"]))).first()
    if not paid:
        raise sv.SisoError("이 점포에서 영수증을 인증한 뒤에 리뷰를 남길 수 있어요.")
    rewarded = store.opt_review and any(
        r.wrote_review for r in session.exec(select(Receipt).where(Receipt.user_id == user.id,
                                                                   Receipt.store_id == store.id)).all())
    rv = Review(user_id=user.id, store_id=store.id, rating=max(1, min(5, rating)), text=text, rewarded=rewarded)
    session.add(rv)
    session.commit()
    session.refresh(rv)
    return rv


# ── 월렛: 이번 달·유효기간 ──────────────────────────────────
def wallet_summary(session: Session, user: User, now: datetime) -> dict:
    ledger = list(session.exec(select(Ledger).where(Ledger.user_id == user.id).order_by(Ledger.at)).all())
    month = [l for l in ledger if (l.at.year, l.at.month) == (now.year, now.month)]
    # 유효기간: 먼저 받은 시소부터 쓴 것으로 보고(선입선출) 남은 묶음마다 만료일을 계산한다.
    lots = [[l.at + timedelta(days=pb.SISO_VALID_DAYS), l.amount] for l in ledger if l.amount > 0]
    spend = -sum(l.amount for l in ledger if l.amount < 0)
    for lot in lots:
        take = min(lot[1], spend)
        lot[1] -= take
        spend -= take
    lots = [l for l in lots if l[1] > 0]
    soon = sum(a for exp, a in lots if exp <= now + timedelta(days=pb.EXPIRY_WARN_DAYS))
    return dict(month_earned=sum(l.amount for l in month if l.kind in EARN_KINDS),
                month_used=-sum(l.amount for l in month if l.kind == "use"),
                next_expiry=min((exp for exp, _ in lots), default=None), expiring_soon=soon)


# ── 내 활동 ────────────────────────────────────────────────
def my_activity(session: Session, user: User) -> dict:
    checkins = list(session.exec(select(Checkin).where(Checkin.user_id == user.id).order_by(Checkin.at)).all())
    receipts = list(session.exec(select(Receipt).where(Receipt.user_id == user.id,
                                                       Receipt.status.in_(["pending", "approved"]))
                                 .order_by(Receipt.paid_at)).all())
    stores = {s.id: s for s in session.exec(select(Store)).all()}
    alleys: dict[str, int] = {}
    for r in receipts:
        a = stores[r.store_id].alley if r.store_id in stores else "?"
        alleys[a] = alleys.get(a, 0) + 1
    stays = []
    for c in checkins:
        mine = [r for r in receipts if r.checkin_id == c.id]
        if mine:
            stays.append(dict(checkin=c, last=mine[-1].paid_at, n=len(mine),
                              minutes=max(0, int((mine[-1].paid_at - c.at).total_seconds() // 60))))
    visits = list(session.exec(select(SpotVisit).where(SpotVisit.user_id == user.id)
                               .order_by(SpotVisit.at.desc())).all())
    resv = list(session.exec(select(Reservation).where(Reservation.user_id == user.id)
                             .order_by(Reservation.visit_at.desc())).all())
    # 내가 쓴 영수증(거절·환불 포함 전부), 내가 쓴 리뷰
    my_receipts = list(session.exec(select(Receipt).where(Receipt.user_id == user.id)
                                    .order_by(Receipt.created_at.desc())).all())
    reviews = list(session.exec(select(Review).where(Review.user_id == user.id)
                                .order_by(Review.created_at.desc())).all())
    # 방문한 상점: 영수증 인증(대기·승인)과 시소 페이 결제를 가게별로 묶어 최근 방문 순
    seen: dict[int, dict] = {}

    def _mark(store_id: int, at: datetime, how: str) -> None:
        if store_id not in stores:
            return
        p = seen.setdefault(store_id, dict(store=stores[store_id], n=0, last=at, how=set()))
        p["n"] += 1
        p["last"] = max(p["last"], at)
        p["how"].add(how)
    for r in receipts:
        _mark(r.store_id, r.paid_at, "영수증")
    for pay in session.exec(select(Payment).where(Payment.user_id == user.id, Payment.status == "paid")).all():
        if not pay.receipt_id:  # 자동 영수증이 있는 결제는 위 영수증으로 이미 셌다
            _mark(pay.store_id, pay.created_at, "시소 페이")
    places = sorted(seen.values(), key=lambda p: p["last"], reverse=True)
    # 방문한 명소: 명소별로 묶어(같은 명소 여러 날) 최근 순
    spot_seen: dict[int, dict] = {}
    for v in visits:
        sp = spot_seen.setdefault(v.spot_id, dict(spot_id=v.spot_id, name=v.spot_name, n=0, last=v.at, siso=0))
        sp["n"] += 1
        sp["siso"] += v.siso
    return dict(checkins=checkins[::-1], receipts=receipts[::-1], alleys=sorted(alleys.items(), key=lambda x: -x[1]),
                stays=stays[::-1], visits=visits, reservations=resv, stores=stores,
                places=places, spots=list(spot_seen.values()), my_receipts=my_receipts, reviews=reviews)


def top_alleys(rows: list[dict], n: int = 3) -> list[dict]:
    """지도 행(_store_rows)에서 골목별 최고 페이백률 상위 n곳."""
    best: dict[str, dict] = {}
    for r in rows:
        if r["alley"] not in best or r["rate_bp"] > best[r["alley"]]["rate_bp"]:
            best[r["alley"]] = r
    return sorted(best.values(), key=lambda r: -r["rate_bp"])[:n]
