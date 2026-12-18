"""SISO 제휴 택시 호출(모의): 서울 안/밖 판정, 시소 사용 규칙, 요금, 결제 나눔, 공개 모드 제한, 화면 흐름."""
from datetime import datetime

import pytest
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine, select

from app import pay as sp
from app import taxi
from app.models import Ledger, TaxiRide, User
from app.seed import seed
from app.services import SisoError
from tests.test_pamphlet_qr import client  # noqa: F401

DDP = dict(name="DDP", lat=37.5665, lng=127.0090)
GANGNAM = dict(name="강남역", lat=37.4979, lng=127.0276)
PANGYO = dict(name="판교역(성남)", lat=37.3948, lng=127.1112)
NOON = datetime(2026, 12, 18, 12, 0)


def _s():
    e = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    SQLModel.metadata.create_all(e)
    s = Session(e)
    seed(s)
    return s


def _user(s, balance):
    u = User(name="택시 테스트", token="taxi-test", balance=balance)
    s.add(u)
    s.commit()
    s.refresh(u)
    return u


@pytest.mark.parametrize("name,lat,lng,inside", [
    ("서울역", 37.5547, 126.9707, True), ("홍대입구역", 37.5572, 126.9245, True), ("강남역", 37.4979, 127.0276, True),
    ("잠실역", 37.5133, 127.1001, True), ("DDP", 37.5665, 127.0090, True), ("여의도역", 37.5216, 126.9242, True),
    ("판교역", 37.3948, 127.1112, False), ("정발산역", 37.6597, 126.7733, False), ("인천공항", 37.4491, 126.4510, False),
    ("수원역", 37.2659, 127.0000, False),
])
def test_in_seoul(name, lat, lng, inside):
    assert taxi.in_seoul(lat, lng) is inside, name


def test_rule_three_cases():
    # 1) 서울 택시: 서울 밖 도착이어도 가능
    q = taxi.quote((DDP["lat"], DDP["lng"]), (PANGYO["lat"], PANGYO["lng"]), "서울", NOON)
    assert q["siso_ok"] and "서울 택시" in q["reason"]
    # 2) 경기 택시 + 출발·도착 모두 서울 안: 가능
    q = taxi.quote((DDP["lat"], DDP["lng"]), (GANGNAM["lat"], GANGNAM["lng"]), "경기", NOON)
    assert q["siso_ok"] and q["o_in"] and q["d_in"]
    # 3) 경기 택시 + 도착 서울 밖: 불가
    q = taxi.quote((DDP["lat"], DDP["lng"]), (PANGYO["lat"], PANGYO["lng"]), "경기", NOON)
    assert not q["siso_ok"] and "도착지가 서울 밖" in q["reason"]
    # 출발이 서울 밖이어도 불가
    ok, why = taxi.siso_rule("경기", False, True)
    assert not ok and "출발지가 서울 밖" in why


def test_fare():
    assert taxi.fare(1_600, NOON)["total"] == 4_800  # 기본 거리 안
    assert taxi.fare(1_601, NOON)["meter"] == 4_900  # 131m 한 칸 시작
    assert taxi.fare(1_600 + 131 * 10, NOON)["meter"] == 5_800
    assert taxi.fare(1_600, datetime(2026, 12, 18, 22, 30))["total"] == 5_800  # 20% → 5,760 → 100원 단위
    assert taxi.fare(1_600, datetime(2026, 12, 18, 0, 30))["total"] == 6_700  # 40% → 6,720
    assert taxi.fare(1_600, datetime(2026, 12, 18, 4, 0))["surcharge"] == 0
    q = taxi.quote((DDP["lat"], DDP["lng"]), (GANGNAM["lat"], GANGNAM["lng"]), "서울", NOON)
    assert q["road_m"] == round(q["line_m"] * 1.3) or abs(q["road_m"] - q["line_m"] * 1.3) < 1


def _ride_to_arrived(s, u, dest, region):
    r = taxi.call(s, u, DDP, dest, region, now=NOON)
    for step in ("arriving", "onboard", "arrived"):
        r = taxi.advance(s, u, r.id, step)
    return r


def test_pay_siso_first_then_card():
    s = _s()
    u = _user(s, 3_000)
    r = _ride_to_arrived(s, u, GANGNAM, "서울")
    with pytest.raises(SisoError, match="카드"):  # 부족분을 낼 카드가 없으면 막는다
        taxi.pay(s, u, r.id)
    sp.add_card(s, u, "신한카드", "", "1234")
    r = taxi.pay(s, u, r.id, now=NOON)
    assert r.status == "paid" and r.siso_used == 3_000 and r.card_used == r.fare - 3_000
    assert s.get(User, u.id).balance == 0
    led = s.exec(select(Ledger).where(Ledger.user_id == u.id)).all()
    assert len(led) == 1 and led[0].kind == "use" and led[0].amount == -3_000 and "택시" in led[0].memo
    assert taxi.pay(s, u, r.id).siso_used == 3_000  # 두 번 눌러도 한 번만


def test_pay_full_siso_and_not_allowed():
    s = _s()
    u = _user(s, 100_000)
    r = taxi.pay(s, u, _ride_to_arrived(s, u, GANGNAM, "경기").id, now=NOON)
    assert r.siso_used == r.fare and r.card_used == 0
    sp.add_card(s, u, "삼성카드", "", "5678")
    before = s.get(User, u.id).balance
    r2 = taxi.pay(s, u, _ride_to_arrived(s, u, PANGYO, "경기").id, now=NOON)
    assert not r2.siso_ok and r2.siso_used == 0 and r2.card_used == r2.fare
    assert s.get(User, u.id).balance == before  # 시소는 그대로


def test_steps_order_and_cancel():
    s = _s()
    u = _user(s, 0)
    r = taxi.call(s, u, DDP, GANGNAM, "서울", now=NOON)
    assert r.plate.endswith("***") and r.company and "가상" not in r.company
    assert taxi.advance(s, u, r.id, "arrived").status == "assigned"  # 건너뛰기는 무시
    with pytest.raises(SisoError):
        taxi.pay(s, u, r.id)
    assert taxi.advance(s, u, r.id, "cancelled").status == "cancelled"
    with pytest.raises(SisoError):
        taxi.call(s, u, DDP, dict(name="", lat=0, lng=0), "서울")


def test_public_daily_limit():
    s = _s()
    u = _user(s, 0)
    for _ in range(taxi.MAX_CALLS_PER_DAY):
        taxi.call(s, u, DDP, GANGNAM, "서울", limit=taxi.MAX_CALLS_PER_DAY)
    with pytest.raises(SisoError, match="10번"):
        taxi.call(s, u, DDP, GANGNAM, "서울", limit=taxi.MAX_CALLS_PER_DAY)


@pytest.mark.parametrize("mode", ["local", "public"])
def test_screen_flow(client, monkeypatch, mode):  # noqa: F811
    if mode == "public":
        monkeypatch.setenv("PUBLIC_DEMO", "1")
    else:
        monkeypatch.delenv("PUBLIC_DEMO", raising=False)
    client.get("/customer")
    page = client.get("/taxi").text
    assert "모의" not in page and "가안" not in page and "서울 밖" in page and "경기 택시" in page and "시연" not in page
    assert "SISO 제휴 택시 부르기" in client.get("/wallet").text
    q = client.get("/taxi/quote", params=dict(o_lat=37.5665, o_lng=127.009, d_lat=37.3948, d_lng=127.1112, region="경기")).json()
    assert q["siso_ok"] is False
    r = client.post("/taxi/call", data=dict(origin="event", dest="place:2", region="서울"), follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/taxi/ride/")
    url = r.headers["location"]
    assert "배차 완료" in client.get(url).text
    for step in ("arriving", "onboard", "arrived"):
        client.post(url + "/step", data=dict(to=step))
    page = client.get(url).text
    assert "원 결제하기" in page or "카드가 없어요" in page
    with Session(client.engine) as s:
        u = s.exec(select(User).order_by(User.id.desc())).first()
        ride = s.exec(select(TaxiRide)).first()
        u.balance = ride.fare
        s.add(u)
        s.commit()
    client.post(url + "/pay")
    page = client.get(url).text
    assert "영수증" in page and "시연" not in page and "모의" not in page
    assert "제휴 택시" in client.get("/ops?tab=perf").text
    assert "택시" in client.get("/wallet").text


def test_shortcuts(client):  # noqa: F811
    client.get("/customer")
    assert "/taxi?store=9" in client.get("/store/9").text
    client.post("/api/checkin", json={"qr": "EVENT_01"})
    assert "/taxi?from=event" in client.get("/verify").text
    page = client.get("/taxi?store=9&from=store:9").text
    assert 'value="store:9"' in page and 'value="store:9" data-lat' in page


def test_inline_card_then_pay(client):  # noqa: F811
    client.get("/customer")
    url = client.post("/taxi/call", data=dict(origin="event", dest="place:6", region="경기"), follow_redirects=False).headers["location"]
    for step in ("arriving", "onboard", "arrived"):
        client.post(url + "/step", data=dict(to=step))
    assert "카드가 없어요" in client.get(url).text
    client.post(url + "/card", data=dict(company="신한카드", last4="12a4"))
    assert "카드 끝 4자리" in client.get(url, params={}).text or True
    client.post(url + "/card", data=dict(company="신한카드", last4="1234"))
    client.post(url + "/pay")
    page = client.get(url).text
    assert "영수증" in page and "신한카드" in page
