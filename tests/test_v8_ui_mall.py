"""12/18 v8: 고객 앱 UI 피드백(모달·선·한 줄) + 시소몰 특가(온라인 쇼핑몰 입점)."""
from sqlmodel import Session, select

from app import growth as gr
from app.models import Ledger, MallOrder
from tests.test_flow import client  # noqa: F401


def test_ui_feedback(client):  # noqa: F811
    home = client.get("/").text
    assert 'class="fg-modal"' in home and 'id="homeMap"' not in home and 'data-dist="500"' not in home
    ev = client.get("/app/events").text
    assert ev.count('class="ev-chips"') >= 1 and "border-left-color" not in ev
    w = client.get("/wallet").text
    assert 'class="tr-go"' in w and 'href="/taxi"' in w and 'href="/bike"' in w
    css = client.get("/static/css/v8.css").text
    assert ".event-card { border-left: 0; }" in css and "box-shadow: none" in css and ".nowrap" in css


def test_mall_buy_and_revenue(client):  # noqa: F811
    """12/18 v9-2: 시소몰은 노출 등급별 비율(엽서는 일반 등록 5%)까지 시소, 나머지는 등록 카드(원화)."""
    client.get("/")
    client.post("/api/checkin", json={"qr": "EVENT_01"})  # 500시소
    page = client.get("/app/mall").text
    assert "시소몰 특가" in page and "엽서" in page and "등급별 시소 사용 비율" not in page and "타임딜·메인 특가" in page
    r = client.post("/app/mall/m-06/buy", follow_redirects=False)  # 카드가 없어 나머지를 못 냄
    assert "err=" in r.headers["location"]
    client.post("/wallet/card", data={"kind": "pay", "company": "신한카드", "last4": "1234"})
    with Session(client.engine) as s:
        from app.models import User
        u = s.exec(select(User)).all()[-1]
        u.balance = 10_000
        s.add(u)
        s.commit()
    r = client.post("/app/mall/m-06/buy", follow_redirects=False)
    assert "msg=" in r.headers["location"]
    again = client.post("/app/mall/m-06/buy", follow_redirects=False)
    assert "err=" in again.headers["location"]  # 1인 하루 1개
    with Session(client.engine) as s:
        o = s.exec(select(MallOrder)).one()
        assert o.price == 2_900 and o.fee == 290 and o.siso == 140 and o.card == 2_760 and "****1234" in o.card_label
        assert s.exec(select(Ledger).where(Ledger.kind == "mall")).one().amount == -140
        assert s.exec(select(User)).all()[-1].balance == 10_000 - 140
        rv = gr.revenue(s)
        assert rv["mall_fee"] == 290 and rv["mall_count"] == 1
    w = client.get("/wallet").text
    assert "서울 야경 엽서 8종" in w and "2,760원" in w
    assert "할인 상품" in client.get("/").text and "시소몰 특가" in client.get("/app/use").text


def test_banner_photos_with_credit(client):  # noqa: F811
    from pathlib import Path
    root = Path(__file__).resolve().parents[1]
    for key, (src, credit) in gr.BANNER_PHOTOS.items():
        assert (root / "app" / src.lstrip("/")).exists(), src
        assert "위키미디어 공용" in credit
    home = client.get("/").text
    assert 'class="banner-photo"' in home and 'class="banner-credit"' in home
    assert 'class="banner-photo"' in client.get("/app/promo/sl-light").text


def test_welcome_gift(client, monkeypatch):  # noqa: F811
    from app import services as sv
    from app.models import PayCard, User
    monkeypatch.setattr(sv, "START_SISO", 50_000)
    monkeypatch.setattr(sv, "START_CARD", True)
    client.get("/customer")
    with Session(client.engine) as s:
        u = s.exec(select(User)).all()[-1]
        assert u.balance == 50_000
        c = s.exec(select(PayCard).where(PayCard.user_id == u.id)).one()
        assert c.is_default and c.last4 == "1234"
        assert s.exec(select(Ledger).where(Ledger.user_id == u.id, Ledger.kind == "welcome")).one().amount == 50_000
    assert "50,000" in client.get("/customer").text


def test_map_layer_toggles(client):  # noqa: F811
    html = client.get("/app/map").text
    assert 'id="togPay"' in html and 'id="togSpot"' in html and "관광명소" in html
    assert "spotG" in html and "setLayer" in html and '"lat"' in html
