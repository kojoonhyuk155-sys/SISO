from datetime import datetime, timedelta

import pytest
from sqlmodel import Session, SQLModel, create_engine, select
from sqlalchemy.pool import StaticPool

from app import payback as pb
from app import services as sv
from app.models import Checkin, Event, Store, User
from app.seed import seed


# ── 산식 ────────────────────────────────────────────────
def test_v2_examples_market_jeon_40000():
    """재계산 v2 예시: 시장전집 3(S 0.39, 가게 선택 1%p), 4만 원."""
    n = pb.compute_rate(is_franchise=False, s=0.39, promo_bp=100)
    a = pb.compute_rate(is_franchise=False, s=0.39, promo_bp=100, after=True)
    l = pb.compute_rate(is_franchise=False, s=0.39, promo_bp=100, after=True, linked=True)
    assert (n.total_bp, a.total_bp, l.total_bp) == (695, 895, 1195)
    assert [pb.siso_for(40_000, r.total_bp) for r in (n, a, l)] == [2_780, 3_580, 4_780]


def test_v2_most_quiet_and_most_busy():
    kw = dict(is_franchise=False, s=1.0, promo_bp=100, actions_used={"crew"}, actions_enabled={"crew"})
    assert pb.compute_rate(**kw).total_bp == 1000
    assert pb.compute_rate(**kw, after=True).total_bp == 1200
    assert pb.compute_rate(**kw, after=True, linked=True).total_bp == 1500
    busy = [pb.compute_rate(is_franchise=False, s=0.0, after=a, linked=l).total_bp
            for a, l in ((False, False), (True, False), (True, True))]
    assert busy == [400, 600, 900]


def test_v2_base_is_store_2_plus_public_2():
    r = pb.compute_rate(is_franchise=False, s=0.0)
    assert r.base_bp == 400 and r.store_bp == 200 and r.public_bp == 200
    assert pb.compute_rate(is_franchise=True, s=0.0).total_bp == 400  # 시범: 프랜차이즈도 같은 계산


def test_low_demand_is_5pct_times_s():
    assert pb.compute_rate(is_franchise=False, s=0.5).low_demand_bp == 250


def test_only_crew_action_counts():
    rate = pb.compute_rate(is_franchise=False, s=0.0, actions_used={"reservation", "crew", "review"},
                           actions_enabled={"reservation", "crew", "review"})
    assert rate.actions == ["crew"] and rate.total_bp == 450


def test_cap_cuts_public_low_demand_first_then_after():
    kw = dict(is_franchise=False, s=1.0, promo_bp=100, actions_used={"crew"}, actions_enabled={"crew"})
    n = pb.compute_rate(**kw)  # 4 + 5 + 1 + 0.5 = 10.5 → 10
    assert n.raw_bp == 1050 and n.capped and n.low_demand_bp == 450 and n.promo_bp == 100 and n.action_bp == 50
    a = pb.compute_rate(**kw, after=True)  # 12.5 → 12
    assert a.low_demand_bp == 450 and a.after_bp == 200
    big = pb.compute_rate(is_franchise=False, s=1.0, promo_bp=100, after=True, base_bp=900)
    assert big.total_bp == 1200 and big.low_demand_bp == 0 and big.after_bp == 200 and big.base_bp == 900
    assert big.base_bp + big.low_demand_bp + big.after_bp + big.promo_bp + big.action_bp >= big.total_bp


def test_public_average_burden_about_5_1pct():
    """S 평균 0.5, 관람 후 결제 30% 가정: 공공 평균 2 + 2.5 + 0.6 = 5.1%."""
    import random
    rng, tot, n = random.Random(1), 0, 20_000
    for _ in range(n):
        r = pb.compute_rate(is_franchise=False, s=rng.random(), after=rng.random() < 0.3)
        tot += r.public_bp
    assert abs(tot / n - 510) < 10


def test_rounding_down_to_won():
    assert pb.siso_for(12_345, 333) == 411  # 411.0885 → 411


def test_score_b_rules():
    assert pb.score_b("약간 붐빔", True, False)[0] == 0.33
    assert pb.score_b("붐빔", True, False)[0] == 0.0
    assert pb.score_b("붐빔", True, True)[0] == 1.0  # 행사 종료 후 2시간, 행사장 반경 안
    assert pb.score_b("여유", False, False)[0] == 0.5  # 실시간 장소 반경 밖


def test_score_c_rules():
    assert pb.score_c(5, 20, None)[0] == 0.75
    assert pb.score_c(None, 20, "많음")[0] == 1.0
    assert pb.score_c(None, 0, "많음")[0] == 0.0


def test_score_a_percentile():
    sales = [100, 200, 300, 400, 500]
    assert pb.score_a(100, sales)[0] == 1.0
    assert pb.score_a(500, sales)[0] == 0.0
    assert pb.score_a(300, sales)[0] == 0.5


def test_payout_budget_exceeded_gives_base_only():
    rate = pb.compute_rate(is_franchise=False, s=1.0, after=True)
    p = pb.payout(40_000, rate, budget_left=100, store_cap_left=10_000)
    assert p.siso == 1_600 and p.bonus_siso == 0 and p.base_only_reason


def test_payout_store_cap_exceeded_gives_base_only():
    rate = pb.compute_rate(is_franchise=False, s=1.0)
    p = pb.payout(40_000, rate, budget_left=10_000, store_cap_left=0)
    assert p.siso == 1_600 and "점포" in p.base_only_reason


# ── 업무 규칙(메모리 DB) ──────────────────────────────────
@pytest.fixture
def session():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    SQLModel.metadata.create_all(engine)
    with Session(engine) as s:
        seed(s)
        s.add(User(name="방문자 1", token="t" * 32))
        s.commit()
        yield s


def _store(session, name):
    return session.exec(select(Store).where(Store.name == name)).one()


def test_duplicate_approval_number_rejected(session):
    store = _store(session, "시장국수 4")
    sv.submit_receipt(session, user_id=1, store=store, amount=40_000, approval_no="12345678", paid_at=datetime.now())
    with pytest.raises(sv.DuplicateApprovalError):
        sv.submit_receipt(session, user_id=1, store=store, amount=40_000, approval_no="1234-5678",
                          paid_at=datetime.now())


def test_after_event_flow_and_refund(session):
    now = datetime.now()
    event = session.exec(select(Event).where(Event.demo == False)).one()
    session.add(Checkin(user_id=1, event_id=event.id, qr_code=event.qr_code, lat=event.lat, lng=event.lng,
                        at=now - timedelta(minutes=10)))
    session.commit()
    a, b = _store(session, "시장국수 4"), _store(session, "황학 분식 11")
    r1 = sv.submit_receipt(session, user_id=1, store=a, amount=40_000, approval_no="11110000", paid_at=now)
    assert r1.after_applied
    r1 = sv.approve_receipt(session, r1)
    expected1 = pb.siso_for(40_000, r1.rate_bp)
    assert r1.siso == expected1
    r2 = sv.submit_receipt(session, user_id=1, store=b, amount=20_000, approval_no="22220000", paid_at=now)
    r2 = sv.approve_receipt(session, r2)
    assert r2.multi_bonus == pb.MULTI_STORE_BONUS
    user = session.get(User, 1)
    assert user.balance == expected1 + r2.siso + 1_000
    sv.refund_receipt(session, r2)
    session.refresh(user)
    assert user.balance == expected1


def test_cap_applied_in_stored_rate(session):
    store = _store(session, "종로 막걸리 6")  # 예약·크루·리뷰 모두 켬
    r = sv.submit_receipt(session, user_id=1, store=store, amount=40_000, approval_no="33330000",
                          paid_at=datetime.now(), used_reservation=True, crew_size=4, wrote_review=True)
    assert r.rate_bp <= pb.CAP_NORMAL_BP


def _approve(session, store, amount, no, now):
    r = sv.submit_receipt(session, user_id=1, store=store, amount=amount, approval_no=no, paid_at=now)
    return sv.approve_receipt(session, r, now)


def test_month_public_cap_then_store_share_only(session, monkeypatch):
    monkeypatch.setattr(pb, "MONTH_PUBLIC_CAP", 1_000)
    session.exec(select(Store)).first()
    for st in session.exec(select(Store)).all():
        st.monthly_bonus_cap = 10_000_000
        session.add(st)
    sv_budget = sv.daily_budget
    monkeypatch.setattr(sv, "daily_budget", lambda s: 10_000_000)
    now = datetime.now()
    store = _store(session, "시장국수 4")
    r1 = _approve(session, store, 40_000, "70000001", now)
    assert r1.public_siso == 1_000  # 공공 한도 1,000원까지만
    rate = sv.breakdown_of(r1)
    assert r1.siso == pb.siso_for(40_000, rate.store_bp) + 1_000
    r2 = _approve(session, store, 40_000, "70000002", now)
    assert r2.public_siso == 0 and r2.siso == pb.siso_for(40_000, sv.breakdown_of(r2).store_bp)
    assert "공공 지원 한도" in r2.base_only_reason
    assert sv.month_usage(session, 1, now)["public"] == 1_000


def test_month_user_cap_50000(session, monkeypatch):
    monkeypatch.setattr(pb, "MONTH_USER_CAP", 2_000)
    monkeypatch.setattr(sv, "daily_budget", lambda s: 10_000_000)
    now = datetime.now()
    store = _store(session, "시장국수 4")
    r1 = _approve(session, store, 40_000, "71000001", now)
    r2 = _approve(session, store, 40_000, "71000002", now)
    assert r1.siso + r2.siso == 2_000 and "적립 한도" in r2.base_only_reason
    assert pb.MONTH_USER_CAP == 2_000


def test_month_caps_defaults():
    from app import rules
    assert rules.DEFAULTS["month_user_cap"] == 50_000 and rules.DEFAULTS["month_public_cap"] == 25_000
    assert rules.DEFAULTS["base_indie_bp"] == 400 and rules.DEFAULTS["cap_linked_bp"] == 1500


def test_voucher_payment_not_earned(session):
    store = _store(session, "시장국수 4")
    with pytest.raises(sv.SisoError, match="상품권"):
        sv.submit_receipt(session, user_id=1, store=store, amount=40_000, approval_no="72000001",
                          paid_at=datetime.now(), pay_method="voucher")


def test_linked_event_toggle(session):
    from app import rules
    from app.db import set_setting
    now = datetime.now()
    event = session.exec(select(Event).where(Event.demo == False)).one()
    session.add(Checkin(user_id=1, event_id=event.id, qr_code=event.qr_code, lat=event.lat, lng=event.lng,
                        at=now - timedelta(minutes=5)))
    session.commit()
    store = _store(session, "시장국수 4")
    assert rules.is_linked(session, event)  # 기본: DDP 서울라이트만 행사 연계
    rate, _, _ = sv.rate_for_store(session, store, 1, now)
    assert rate.linked and rate.after_bp + (rate.raw_bp - rate.total_bp) >= pb.AFTER_LINKED_BP - 1
    set_setting(session, rules.LINKED_KEY, "")
    session.commit()
    rate2, _, _ = sv.rate_for_store(session, store, 1, now)
    assert not rate2.linked and rate2.after_bp <= pb.AFTER_BP
    demo = session.exec(select(Event).where(Event.demo == True)).first()
    assert demo is None or not rules.is_linked(session, demo)
