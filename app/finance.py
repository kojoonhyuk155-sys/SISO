"""재원 분해·정산·성과 지표(기획안 4-4·8, 모두 가안). 사장님 화면과 운영 보조(/ops)가 함께 쓴다."""
from __future__ import annotations

import json
from datetime import datetime, timedelta
from statistics import median

from sqlmodel import Session, select

from app import payback as pb
from app import services as sv
from app.db import get_setting
from app.models import Checkin, CongestionLog, Ledger, Receipt, Store

# 재원(누가 내는가): 기획안 4-4
FUNDERS = {
    "store": "가게(기본 2%·가게 선택·크루)",
    "public": "공공(기본 2%·한산 가산)",
    "event": "행사 예산(관람 후 가산·2곳 보너스·관람 적립)",
    "spot": "관광지·자치구(명소 적립)",
}


def fee_waived(session: Session) -> bool:
    return get_setting(session, "fee_waived", "1") == "1"  # 시범 4주 수수료 면제(가안), 기본 켬


def split_receipt(r: Receipt) -> dict[str, int]:
    """승인 영수증 1건의 지급 시소를 재원별로 나눈다. 구성 비율대로 나누고 끝수는 점포 몫에 둔다."""
    if r.status not in ("approved", "refunded") or r.siso <= 0:
        return {k: 0 for k in FUNDERS}
    b = json.loads(r.breakdown_json or "{}")
    base = b.get("base_bp", 0)
    store_base = min(pb.STORE_BASE_BP, base)
    if r.base_only_reason and "한도" not in r.base_only_reason:  # 예산·점포 상한: 기본만 지급
        pub = max(0, r.siso - pb.siso_for(r.amount, store_base))
        return dict(store=r.siso - pub, public=pub, event=r.multi_bonus, spot=0)
    total_bp = max(1, b.get("total_bp", 1))
    after = b.get("after_bp", 0)
    linked = b.get("linked", False)
    parts = dict(store=store_base + b.get("action_bp", 0) + b.get("promo_bp", 0),
                 public=base - store_base + b.get("low_demand_bp", 0) + (0 if linked else after),
                 event=after if linked else 0)
    raw = sum(parts.values()) or 1
    scale = min(1.0, total_bp / raw)  # 상한에 걸리면 비율대로 줄인다
    out = {k: int(r.amount * v * scale // 10_000) for k, v in parts.items()}
    if r.public_siso is not None and r.siso < sum(out.values()):  # 1인 월 한도로 공공분이 줄어든 경우
        out["public"], out["event"] = min(out["public"], r.public_siso), 0
    out["store"] = 0
    out["store"] = r.siso - sum(out.values())
    out["event"] += r.multi_bonus
    out["spot"] = 0
    return out


def month_range(now: datetime):
    start = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    nxt = (start + timedelta(days=32)).replace(day=1)
    return start, nxt


def store_month(session: Session, store: Store, now: datetime) -> dict:
    """사장님: 이번 달 성과·정산."""
    start, end = month_range(now)
    rs = [r for r in session.exec(select(Receipt).where(Receipt.store_id == store.id)).all()
          if r.status == "approved" and r.decided_at and start <= r.decided_at < end]
    sales = sum(r.amount for r in rs)
    split = {k: sum(split_receipt(r)[k] for r in rs) for k in FUNDERS}
    burden = split["store"]
    from app.growth import plan_of  # 요금제별 성과 수수료(베이직 1.5%, 스탠다드·프로 1.0%)
    plan = plan_of(store)
    fee = 0 if fee_waived(session) else sum(pb.siso_for(r.amount, plan["fee_bp"]) for r in rs)
    redeemed = -sum(l.amount for l in session.exec(select(Ledger).where(Ledger.store_id == store.id,
                                                                        Ledger.kind == "use")).all()
                    if start <= l.at < end)
    # 증가분(가안) = 이 가게에 SISO로 '처음 온' 방문자(그 가게 첫 영수증 인증)의 결제액만
    first_ids = first_visit_receipt_ids(session, store.id)
    new_sales = sum(r.amount for r in rs if r.id in first_ids)
    contribution = new_sales * (1 - pb.VARIABLE_COST_RATE)
    cost = burden + fee
    bonus_used = sv.store_bonus_in_month(session, store.id, now)
    return dict(plan=plan, receipts=len(rs), sales=sales, issued=sum(r.siso + r.multi_bonus for r in rs), split=split,
                burden=burden, fee=fee, fee_waived=fee_waived(session), redeemed=redeemed,
                net=redeemed - burden - fee, new_sales=new_sales, new_count=sum(1 for r in rs if r.id in first_ids),
                new_share=(new_sales / sales) if sales else None, contribution=round(contribution),
                roi=(contribution / cost) if cost else None, cap=store.monthly_bonus_cap, cap_used=bonus_used)


BREAK_EVEN_NEW_SHARE = (0.09, 0.13)  # 기획안 7-1: 앱 결제 중 신규 고객 9~13%면 본전


def first_visit_receipt_ids(session: Session, store_id: int) -> set[int]:
    """가게별로 이용자마다 가장 먼저 인증한(거절 제외) 영수증 = SISO로 처음 온 방문."""
    first: dict[int, Receipt] = {}
    for r in session.exec(select(Receipt).where(Receipt.store_id == store_id).order_by(Receipt.created_at)).all():
        if r.status != "rejected" and r.user_id not in first:
            first[r.user_id] = r
    return {r.id for r in first.values()}


def settlement(session: Session, now: datetime) -> list[dict]:
    """운영자: 점포별 지급 부담분(정산 계정 적립)과 다른 점포 '시소' 사용 보전(월 1회, 1원=1원)."""
    rows = []
    for s in session.exec(select(Store).order_by(Store.id)).all():
        m = store_month(session, s, now)
        rows.append(dict(store=s, burden=m["burden"], redeemed=m["redeemed"], fee=m["fee"], net=m["net"],
                         sales=m["sales"]))
    return rows


def funding(session: Session, now: datetime) -> dict:
    """운영자: 재원별 지급 분해(전체 누적)와 오늘 가산 예산 소진."""
    rs = session.exec(select(Receipt).where(Receipt.status == "approved")).all()
    tot = {k: 0 for k in FUNDERS}
    for r in rs:
        for k, v in split_receipt(r).items():
            tot[k] += v
    tot["spot"] = sum(l.amount for l in session.exec(select(Ledger).where(Ledger.kind == "spot")).all())
    # 관람 적립은 행사 주최·자치구 몫
    tot["event"] += sum(l.amount for l in session.exec(select(Ledger).where(Ledger.kind == "visit")).all())
    return tot


# ── 성과 지표(기획안 8) ───────────────────────────────────────
TARGETS = dict(conversion=0.30, dwell_min=60, use_rate=0.50, roi=pb.ROI_TARGET)


def kpis(session: Session, now: datetime) -> dict:
    event = sv.get_event(session)
    checkins = session.exec(select(Checkin)).all()
    receipts = [r for r in session.exec(select(Receipt)).all() if r.status in ("pending", "approved")]
    stores = {s.id: s for s in session.exec(select(Store)).all()}
    in_venue = {sid for sid, s in stores.items()
                if pb.haversine_m(s.lat, s.lng, event.lat, event.lng) <= event.radius_m}
    # 1) 골목 방문 전환율: 인증 후 2시간 안에 1km 지정 골목(제휴점) 결제한 인증자 / 인증자
    by_user = {}
    for c in checkins:
        by_user.setdefault(c.user_id, []).append(c)
    converted = 0
    stays = []
    for uid, cs in by_user.items():
        ok = False
        for c in cs:
            mine = [r for r in receipts if r.user_id == uid and r.store_id in in_venue
                    and c.at - timedelta(minutes=1) <= r.paid_at <= c.at + pb.AFTER_WINDOW]
            if mine:
                ok = True
                stays.append(max(0.0, (max(r.paid_at for r in mine) - c.at).total_seconds() / 60))
        converted += ok
    checkers = len(by_user)
    # 3) 저수요 시간대 방문 비중: 결제 시점에 S ≥ 0.6인 점포(가안 기준)에서의 결제 비중
    low = [r for r in receipts if json.loads(r.scores_json or "{}").get("s", 0) >= 0.6]
    # 5) 시소 사용률
    ledger = session.exec(select(Ledger)).all()
    issued = sum(l.amount for l in ledger if l.kind in ("earn", "bonus", "spot", "visit"))
    used = -sum(l.amount for l in ledger if l.kind == "use")
    # 4) 제휴점 야간 매출 변화: 시드 기준선(점포당 분기 야간 매출 ÷ 90일 = 하루 기준선) 대비 오늘 SISO 경유 매출
    today = [r for r in receipts if r.paid_at.date() == now.date()]
    baseline_day = sum(s.quarterly_night_sales for s in stores.values()) / 90
    # 6) 비용 대비 이익
    months = [store_month(session, s, now) for s in stores.values()]
    contrib = sum(m["contribution"] for m in months)
    cost = sum(m["burden"] + m["fee"] for m in months)
    return dict(
        conversion=dict(value=converted / checkers if checkers else None, num=converted, den=checkers),
        dwell=dict(value=median(stays) if stays else None, n=len(stays)),
        low_share=dict(value=len(low) / len(receipts) if receipts else None, num=len(low), den=len(receipts)),
        sales_change=dict(value=sum(r.amount for r in today) / baseline_day if baseline_day else None,
                          today=sum(r.amount for r in today), baseline=round(baseline_day)),
        use_rate=dict(value=used / issued if issued else None, used=used, issued=issued),
        roi=dict(value=contrib / cost if cost else None, contribution=contrib, cost=cost,
                 new_share=(sum(m["new_sales"] for m in months) / sum(m["sales"] for m in months))
                 if sum(m["sales"] for m in months) else None),
    )


# ── 사장님: 오늘 15분 단위 페이백률 변화 ─────────────────────────
def rate_series(session: Session, store: Store, now: datetime, start_hour: int = 12) -> dict:
    """오늘 start_hour~24시 15분 간격의 이 점포 페이백률(조건·애프터 제외).
    지난 시각은 기록된 혼잡도, 이후는 지금 값이 이어진다고 보고 계산한다."""
    event = sv.get_event(session)
    level_now, _ = sv.congestion(session)
    logs = session.exec(select(CongestionLog).order_by(CongestionLog.at)).all()
    sales = [s.quarterly_night_sales for s in session.exec(select(Store)).all()]
    t = now.replace(hour=start_hour, minute=0, second=0, microsecond=0)
    end = now.replace(hour=0, minute=0, second=0, microsecond=0) + timedelta(days=1)
    pts = []
    while t <= end - timedelta(minutes=15):
        lv = level_now
        if t <= now:
            past = [l for l in logs if l.at <= t]
            lv = past[-1].level if past else (logs[0].level if logs else level_now)
        sc = sv.store_scores(session, store, t, lv, sales)
        rate = pb.compute_rate(is_franchise=store.is_franchise, s=sc["s"], actions_used=set(),
                               promo_bp=sv.promo_for(store, t))
        pts.append(dict(t=t.strftime("%H:%M"), bp=rate.total_bp, level=lv, post=sc["post_event"], past=t <= now))
        t += timedelta(minutes=15)
    marks = [dict(t=event.end_at.strftime("%H:%M"), label="행사 종료")] if event.end_at.date() == now.date() else []
    marks += [dict(t=l.at.strftime("%H:%M"), label=f"혼잡도 {l.level}") for l in logs
              if l.at.date() == now.date() and l.at.hour >= start_hour]
    return dict(points=pts, marks=marks[-6:], now=now.strftime("%H:%M"))


# ── 이용자: 오늘 남은 시간 중 페이백률이 가장 높은 때(eatigo식 시간대 미리보기) ──────────
_slot_cache: dict = {}


def best_slot(session: Session, store: Store, now: datetime) -> dict | None:
    """rate_series(15분 산식)에서 지금 이후 가장 높은 페이백률과 그 연속 구간.
    앞으로의 혼잡도는 지금 값이 이어진다고 본 예상이다(조건·애프터 제외). 같은 분 안에서는 다시 계산하지 않는다."""
    level, _ = sv.congestion(session)
    key = (id(session.get_bind()), store.id, now.strftime("%Y%m%d%H%M"), level, store.promo_bp, store.promo_from, store.promo_to)
    if key not in _slot_cache:
        if len(_slot_cache) > 500:
            _slot_cache.clear()
        _slot_cache[key] = _best_slot(session, store, now)
    return _slot_cache[key]


def _best_slot(session: Session, store: Store, now: datetime) -> dict | None:
    cut = now.replace(minute=now.minute // 15 * 15).strftime("%H:%M")
    pts = [p for p in rate_series(session, store, now, start_hour=now.hour)["points"] if p["t"] >= cut]
    if not pts:
        return None
    top = max(p["bp"] for p in pts)
    i = next(k for k, p in enumerate(pts) if p["bp"] == top)
    j = i
    while j + 1 < len(pts) and pts[j + 1]["bp"] == top:
        j += 1
    end_h, end_m = map(int, pts[j]["t"].split(":"))
    end_m += 15
    end = f"{end_h + end_m // 60:02d}:{end_m % 60:02d}"
    return dict(bp=top, start=pts[i]["t"], end=end, now_bp=pts[0]["bp"], is_now=i == 0)


# ── 부정 방지 ──────────────────────────────────────────────
RAPID_MINUTES = 3  # 같은 이용자가 이 시간 안에 영수증을 또 내면 '짧은 시간 연속 제출'로 표시(가안)


def fraud(session: Session) -> dict:
    from app.models import StepLog, User
    users = {u.id: u.name for u in session.exec(select(User)).all()}
    stores = {s.id: s.name for s in session.exec(select(Store)).all()}
    logs = session.exec(select(StepLog).where(StepLog.step == "fraud").order_by(StepLog.at.desc())).all()
    items = [dict(at=l.at, user=users.get(l.user_id, f"#{l.user_id}"),
                  kind="승인번호 중복" if "중복" in (l.detail or "") else "1km 밖 인증" if "1km" in (l.detail or "")
                  else "잘못된 QR", detail=l.detail) for l in logs]
    receipts = session.exec(select(Receipt).order_by(Receipt.user_id, Receipt.created_at)).all()
    for r in receipts:
        if r.status == "refunded":
            items.append(dict(at=r.decided_at or r.created_at, user=users.get(r.user_id, ""), kind="환불 회수",
                              detail=f"{stores.get(r.store_id, '')} {r.amount:,}원, {r.siso + r.multi_bonus:,}시소 회수"))
    prev = None
    for r in receipts:
        if prev and prev.user_id == r.user_id and (r.created_at - prev.created_at) <= timedelta(minutes=RAPID_MINUTES):
            items.append(dict(at=r.created_at, user=users.get(r.user_id, ""), kind="짧은 시간 연속 제출",
                              detail=f"{stores.get(prev.store_id, '')} → {stores.get(r.store_id, '')}, "
                                     f"{int((r.created_at - prev.created_at).total_seconds())}초 간격"))
        prev = r
    items.sort(key=lambda x: x["at"], reverse=True)
    counts = {}
    for i in items:
        counts[i["kind"]] = counts.get(i["kind"], 0) + 1
    return dict(items=items[:30], counts=counts)
