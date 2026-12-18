"""이용자 앱 확장: 이벤트·명소 적립·예약·리뷰·월렛 유효기간·내 활동."""
from datetime import datetime, timedelta

from sqlmodel import Session, select

from app import payback as pb
from app import userapp as ua
from app.models import Ledger, Reservation, Review, Store, User
from tests.test_flow import client  # noqa: F401
from tests.test_users import _submit


def _me(c):
    with Session(c.engine) as s:
        return s.exec(select(User).where(User.token == c.cookies.get("siso_uid"))).one()


def test_pages_open(client):  # noqa: F811
    for url in ("/", "/app/events", "/app/spots", "/app/spots/23", "/app/me", "/wallet", "/store/1"):
        r = client.get(url)
        assert r.status_code == 200, url
    assert "가안" not in client.get("/app/events").text
    assert "가까운 제휴점" in client.get("/app/events").text or "1km 안 제휴점" in client.get("/app/events").text
    assert client.get("/app", follow_redirects=False).status_code == 303


def test_spot_visit_limits(client):  # noqa: F811
    client.get("/")
    bad = client.post("/api/spot-checkin", json={"spot_id": 23, "qr": "WRONG", "demo_location": True})
    assert bad.status_code == 400
    far = client.post("/api/spot-checkin", json={"spot_id": 23, "qr": ua.spot_qr(23), "lat": 37.50, "lng": 127.0})
    assert far.status_code == 400 and "떨어져" in far.json()["message"]
    ok = client.post("/api/spot-checkin", json={"spot_id": 23, "qr": ua.spot_qr(23), "demo_location": True})
    assert ok.json()["ok"]
    again = client.post("/api/spot-checkin", json={"spot_id": 23, "qr": ua.spot_qr(23), "demo_location": True})
    assert again.status_code == 400  # 같은 명소 하루 1번
    assert client.post("/api/spot-checkin", json={"spot_id": 2, "qr": ua.spot_qr(2), "demo_location": True}).json()["ok"]
    third = client.post("/api/spot-checkin", json={"spot_id": 4, "qr": ua.spot_qr(4), "demo_location": True})
    assert third.status_code == 400 and "하루" in third.json()["message"]
    assert _me(client).balance == 2 * pb.SPOT_SISO
    assert "오늘 적립" in client.get("/app/spots").text


def test_reservation_prefills_receipt_and_shows_crew(client):  # noqa: F811
    client.get("/")
    visit = (datetime.now() + timedelta(minutes=30)).strftime("%Y-%m-%dT%H:%M")
    r = client.post("/store/1/reserve", data={"party_size": 4, "visit_at": visit}, follow_redirects=False)
    assert r.status_code == 303 and "msg=" in r.headers["location"]
    assert "크루" in client.get(r.headers["location"]).text
    page = client.post("/receipt/ocr", data={"store_id": 1, "crew_size": 1}).text
    assert 'name="used_reservation"' in page and "checked" in page
    _submit(client, 1, "20000001")
    with Session(client.engine) as s:
        resv = s.exec(select(Reservation)).one()
    assert resv.party_size == 4


def test_review_needs_receipt_and_marks_reward(client):  # noqa: F811
    client.get("/")
    r = client.post("/store/1/review", data={"rating": 5, "text": "좋아요"}, follow_redirects=False)
    assert "err=" in r.headers["location"]
    with Session(client.engine) as s:
        st = s.get(Store, 1)
        st.opt_review = True
        s.add(st)
        s.commit()
    form = {"store_id": 1, "amount": "30000", "approval_no": "30000001",
            "paid_at": datetime.now().strftime("%Y-%m-%dT%H:%M"), "crew_size": 1, "wrote_review": "true"}
    client.post("/receipt/submit", data=form)
    client.post("/store/1/review", data={"rating": 4, "text": "골목이 조용해서 좋았어요"})
    with Session(client.engine) as s:
        rv = s.exec(select(Review)).one()
    assert rv.rewarded
    assert "대가 표시" in client.get("/store/1").text


def test_wallet_expiry_fifo(client):  # noqa: F811
    client.get("/")
    me = _me(client)
    old = datetime.now() - timedelta(days=pb.SISO_VALID_DAYS - 10)
    with Session(client.engine) as s:
        s.add_all([Ledger(user_id=me.id, kind="earn", amount=3000, memo="오래된 적립", at=old),
                   Ledger(user_id=me.id, kind="earn", amount=2000, memo="최근 적립"),
                   Ledger(user_id=me.id, kind="use", amount=-1000, memo="사용")])
        s.commit()
        summ = ua.wallet_summary(s, s.get(User, me.id), datetime.now())
    assert summ["expiring_soon"] == 2000  # 오래된 3,000 중 1,000을 먼저 쓴 것으로 본다
    assert "환급" in client.get("/wallet").text


# ── 사장님 대시보드 ────────────────────────────────────────
def test_owner_dashboard_and_settings(client):  # noqa: F811
    client.get("/")
    page = client.get("/owner?store=1").text
    for word in ("지금 페이백률", "이 지역 수요", "승인 대기", "이번 달 정산", "페이백률 구성", "오늘 페이백률 흐름", "예약 · 좌석", "이번 달 성과"):
        assert word in page, word
    # 직접 가산: 점포 부담 상한 5% 안으로 맞춘다(개인 2% + 행동 3개 1.5% → 직접은 1.5%p까지)
    r = client.post("/owner/store/1", data={"vacancy": "많음", "opt_reservation": "true", "opt_crew": "true",
                                            "opt_review": "true", "promo_bp": "150", "promo_from": "0",
                                            "promo_to": "24"}, follow_redirects=False)
    assert r.status_code == 303
    with Session(client.engine) as s:
        assert s.get(Store, 1).promo_bp == 150
        st = s.get(Store, 2)  # 프랜차이즈 1.5% + 행동 3개 1.5% → 2%p 여유, 직접 1.5%p 그대로
    assert "직접 가산" in client.get("/owner?store=1").text


def test_full_seats_pause_low_demand(client):  # noqa: F811
    from app import services as sv
    from datetime import datetime as dt
    with Session(client.engine) as s:
        st = s.get(Store, 1)
        before = sv.store_scores(s, st, dt.now())["s"]
        st.vacancy = "없음"
        s.add(st)
        s.commit()
        after = sv.store_scores(s, st, dt.now())
    assert before > 0 and after["s"] == 0 and after["full"]


def test_promo_only_in_window(client):  # noqa: F811
    from app import services as sv
    with Session(client.engine) as s:
        st = s.get(Store, 1)
        st.promo_bp, st.promo_from, st.promo_to = 100, 17, 19
        assert sv.promo_for(st, datetime(2026, 12, 18, 18, 0)) == 100
        assert sv.promo_for(st, datetime(2026, 12, 18, 19, 0)) == 0


def test_finance_split_sums_to_paid(client):  # noqa: F811
    from app import finance as fin
    client.get("/")
    client.post("/api/checkin", json={"qr": "SISO-DDP-SEOULLIGHT", "demo_location": True})
    rid = _submit(client, 1, "40000001")
    client.post(f"/owner/receipt/{rid}/approve", data={"back_store": ""})
    with Session(client.engine) as s:
        from app.models import Receipt
        r = s.get(Receipt, rid)
        parts = fin.split_receipt(r)
        assert sum(parts.values()) == r.siso + r.multi_bonus and parts["public"] > 0 and parts["event"] > 0
        k = fin.kpis(s, datetime.now())
    assert k["conversion"]["value"] == 1.0


def test_roi_counts_only_first_visits(client):  # noqa: F811
    from fastapi.testclient import TestClient
    from app import finance as fin
    from app.main import app
    a, b = client, TestClient(app)
    a.get("/"); b.get("/")
    ids = [_submit(a, 3, "50000001"), _submit(a, 3, "50000002"), _submit(b, 3, "50000003")]
    for rid in ids:
        a.post(f"/owner/receipt/{rid}/approve", data={"back_store": ""})
    with Session(a.engine) as s:
        m = fin.store_month(s, s.get(Store, 3), datetime.now())
    assert m["sales"] == 120_000 and m["new_sales"] == 80_000 and m["new_count"] == 2  # a의 두 번째 방문은 증가분 아님
    assert abs(m["contribution"] - 80_000 * (1 - pb.VARIABLE_COST_RATE)) < 1
    assert m["roi"] == m["contribution"] / (m["burden"] + m["fee"])
