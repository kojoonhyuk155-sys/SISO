from datetime import datetime, timedelta

import pytest
from sqlmodel import Session, SQLModel, create_engine, select
from sqlalchemy.pool import StaticPool

from app import payback as pb
from app import services as sv
from app.models import Checkin, Event, Store, User
from app.seed import seed


# ── 산식 ────────────────────────────────────────────────
def test_example_40000_indie_s1_after_is_7pct_2800():
    rate = pb.compute_rate(is_franchise=False, s=1.0, after=True)
    assert rate.total_bp == 700  # 2% + 3%p + 2%p
    assert pb.siso_for(40_000, rate.total_bp) == 2_800


def test_franchise_base_is_1_5pct():
    rate = pb.compute_rate(is_franchise=True, s=0.0)
    assert rate.total_bp == 150
    assert pb.siso_for(40_000, rate.total_bp) == 600


def test_low_demand_is_3pct_times_s():
    assert pb.compute_rate(is_franchise=False, s=0.5).low_demand_bp == 150


def test_actions_only_when_store_enabled():
    rate = pb.compute_rate(is_franchise=False, s=0.0, actions_used={"reservation", "crew", "review"},
                           actions_enabled={"crew"})
    assert rate.actions == ["crew"]
    assert rate.total_bp == 250


def test_cap_normal_and_after():
    # 현재 가안 비율로는 개인 점포 최대치가 상한과 같아서, 기본률을 높인 가정으로 상한 동작을 확인한다.
    normal = pb.compute_rate(is_franchise=False, s=1.0, actions_used={"reservation", "crew", "review"}, base_bp=300)
    assert normal.raw_bp == 750 and normal.total_bp == 650 and normal.capped
    after = pb.compute_rate(is_franchise=False, s=1.0, actions_used={"reservation", "crew", "review"},
                            after=True, base_bp=300)
    assert after.raw_bp == 950 and after.total_bp == 850 and after.capped
    full = pb.compute_rate(is_franchise=False, s=1.0, actions_used={"reservation", "crew", "review"}, after=True)
    assert full.total_bp == 850 and not full.capped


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
    assert p.siso == 800 and p.bonus_siso == 0 and p.base_only_reason


def test_payout_store_cap_exceeded_gives_base_only():
    rate = pb.compute_rate(is_franchise=False, s=1.0)
    p = pb.payout(40_000, rate, budget_left=10_000, store_cap_left=0)
    assert p.siso == 800 and "점포" in p.base_only_reason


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
