"""따릉이 타기: 이용권 → 대여 → 빨리 가기 → 반납 → 초과 요금 정산 → 결제(시소 먼저, 부족분 카드) → 영수증."""
from datetime import datetime

import pytest
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine, select

from app import bike
from app import pay as sp
from app.models import BikeRide, Ledger, Receipt, Store, User
from app.seed import seed
from app.services import SisoError
from tests.test_pamphlet_qr import client  # noqa: F401

NIGHT = datetime(2026, 12, 18, 21, 0)


def _s():
    e = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    SQLModel.metadata.create_all(e)
    s = Session(e)
    seed(s)
    return s


def _user(s, balance):
    u = User(name="따릉이 테스트", token="bike-test", balance=balance)
    s.add(u)
    s.commit()
    s.refresh(u)
    return u


def _start():
    return bike.stations()[0][0]["name"]


def _end():
    return bike.stations()[0][1]["name"]


@pytest.mark.parametrize("minutes,allowed,fee", [(0, 60, 0), (60, 60, 0), (61, 60, 200), (65, 60, 200), (66, 60, 400),
                                                 (90, 60, 1200), (120, 120, 0), (150, 120, 1200)])
def test_over_fee(minutes, allowed, fee):
    assert bike.over_fee(minutes, allowed) == fee


def test_bike_number():
    assert bike.clean_bike_no("12345") == "SPB-12345"
    assert bike.clean_bike_no("SPB-54321") == "SPB-54321"
    with pytest.raises(SisoError, match="5자리"):
        bike.clean_bike_no("123")


def test_full_ride_siso_then_card():
    s = _s()
    u = _user(s, 1_500)
    r = bike.rent(s, u, "1h", _start(), "", now=NIGHT)
    assert r.status == "riding" and r.bike_no.startswith("SPB-") and r.base_fee == 1_000
    with pytest.raises(SisoError, match="타고 있는"):
        bike.rent(s, u, "1h", _start(), "", now=NIGHT)
    for m in (30, 30, 10):
        bike.forward(s, u, r.id, m)
    with pytest.raises(SisoError, match="반납한 뒤"):
        bike.pay(s, u, r.id, now=NIGHT)
    r = bike.give_back(s, u, r.id, _end(), now=NIGHT)
    assert (r.status, r.ride_min, r.over_fee, r.total) == ("returned", 70, 400, 1_400)
    r = bike.pay(s, u, r.id, now=NIGHT)
    assert (r.status, r.siso_used, r.card_used) == ("paid", 1_400, 0)
    s.refresh(u)
    assert u.balance == 100
    memo = s.exec(select(Ledger).where(Ledger.user_id == u.id)).all()[-1].memo
    assert memo.startswith("교통 사용 · 따릉이 1시간권") and "70분" in memo
    assert bike.total_used(s) == dict(n=1, siso=1_400, card=0)
    # 두 번째: 시소가 모자라면 카드가 필요
    r2 = bike.rent(s, u, "2h", _start(), "54321", now=NIGHT)
    bike.forward(s, u, r2.id, 10)
    bike.give_back(s, u, r2.id, _end(), now=NIGHT)
    with pytest.raises(SisoError, match="카드가 없어요"):
        bike.pay(s, u, r2.id, now=NIGHT)
    sp.add_card(s, u, "신한카드", "따릉이 결제", "1234")
    r2 = bike.pay(s, u, r2.id, now=NIGHT)
    assert (r2.siso_used, r2.card_used, r2.bike_no) == (100, 1_900, "SPB-54321")


def test_cancel_only_before_riding():
    s = _s()
    u = _user(s, 5_000)
    r = bike.rent(s, u, "1h", _start(), "", now=NIGHT)
    assert bike.cancel(s, u, r.id).status == "cancelled"
    r = bike.rent(s, u, "1h", _start(), "", now=NIGHT)
    bike.forward(s, u, r.id, 10)
    with pytest.raises(SisoError, match="취소할 수 없어요"):
        bike.cancel(s, u, r.id)


def test_blocked_after_drinking():
    s = _s()
    u = _user(s, 5_000)
    pub = s.exec(select(Store).where(Store.category == "주점")).first()
    s.add(Receipt(user_id=u.id, store_id=pub.id, amount=30_000, approval_no="B-1", paid_at=NIGHT.replace(hour=19), status="approved"))
    s.commit()
    with pytest.raises(SisoError, match="택시"):
        bike.rent(s, u, "1h", _start(), "", now=NIGHT)


def test_public_daily_limit():
    s = _s()
    u = _user(s, 0)
    for _ in range(bike.MAX_RIDES_PER_DAY):
        r = bike.rent(s, u, "1h", _start(), "", now=NIGHT, limit=bike.MAX_RIDES_PER_DAY)
        bike.cancel(s, u, r.id)
    with pytest.raises(SisoError, match="10번"):
        bike.rent(s, u, "1h", _start(), "", now=NIGHT, limit=bike.MAX_RIDES_PER_DAY)


def test_other_user_cannot_open():
    s = _s()
    u = _user(s, 0)
    v = User(name="다른 사람", token="bike-other")
    s.add(v)
    s.commit()
    r = bike.rent(s, u, "1h", _start(), "", now=NIGHT)
    with pytest.raises(SisoError):
        bike.get(s, v, r.id)


@pytest.mark.parametrize("mode", ["local", "public"])
def test_screen_flow(client, monkeypatch, mode):  # noqa: F811
    if mode == "public":
        monkeypatch.setenv("PUBLIC_DEMO", "1")
    else:
        monkeypatch.delenv("PUBLIC_DEMO", raising=False)
    client.get("/customer")
    assert 'href="/bike"' in client.get("/wallet").text
    page = client.get("/bike").text
    assert "1시간권" in page and "2시간권" in page and "잠금 풀고 출발하기" in page
    for w in ("모의", "가안", "가상", "시연", "체험판"):
        assert w not in page
    r = client.post("/bike/rent", data=dict(pass_key="1h", start=_start(), bike_no="12345"), follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/bike/ride/")
    url = r.headers["location"]
    assert client.get("/bike", follow_redirects=False).headers["location"] == url  # 타는 중이면 주행 화면으로
    page = client.get(url).text
    assert "SPB-12345" in page and "0</b><span>분 주행" in page and "10분 지나기" in page
    client.post(url + "/forward", data=dict(minutes=30))
    client.post(url + "/forward", data=dict(minutes=30))
    client.post(url + "/forward", data=dict(minutes=10))
    assert "10분 초과" in client.get(url).text
    client.post(url + "/return", data=dict(end=_end()))
    page = client.get(url).text
    assert "정산" in page and "1,400원" in page
    with Session(client.engine) as s:
        u = s.exec(select(User).order_by(User.id.desc())).first()
        u.balance = 400
        s.add(u)
        s.commit()
    assert "카드가 없어요" in client.get(url).text
    client.post(url + "/card", data=dict(company="신한카드", last4="1234"))
    client.post(url + "/pay")
    page = client.get(url).text
    assert "영수증" in page and "신한카드" in page and "SPB-12345" in page
    for w in ("모의", "가안", "가상", "시연"):
        assert w not in page
    with Session(client.engine) as s:
        ride = s.exec(select(BikeRide)).first()
        assert (ride.siso_used, ride.card_used) == (400, 1_000)
    assert "따릉이 (1건)" in client.get("/ops?tab=perf").text


def test_drank_screen_offers_taxi(client):  # noqa: F811
    client.get("/customer")
    with Session(client.engine) as s:
        u = s.exec(select(User).order_by(User.id.desc())).first()
        pub = s.exec(select(Store).where(Store.category == "주점")).first()
        s.add(Receipt(user_id=u.id, store_id=pub.id, amount=30_000, approval_no="B-1", paid_at=datetime.now(), status="approved"))
        s.commit()
    page = client.get("/bike").text
    assert "빌릴 수 없어요" in page and 'href="/taxi"' in page and "잠금 풀고" not in page
    assert "택시 부르기" in client.get("/wallet").text


def test_reserve_party_size_shown(client):  # noqa: F811
    """예약 인원 칸이 한 줄을 다 쓰고(좁아서 잘리지 않게), 예약한 인원이 고객·사장님·카운터에 '○명'으로 보인다."""
    client.get("/customer")
    page = client.get("/store/9").text
    assert 'class="resv-fields"' in page and 'id="ps" style="width:100%"' in page and "5명 · 크루" in page
    r = client.post("/store/9/reserve", data=dict(party_size="5", visit_at=datetime.now().strftime("%Y-%m-%dT23:30")),
                    follow_redirects=False)
    assert "5%EB%AA%85" in r.headers["location"] or "5명" in r.headers["location"]
    assert "5명 예약돼 있어요" in client.get("/store/9").text
    assert "5명" in client.get("/app/me").text
    assert "5명" in client.get("/owner?store=9").text
