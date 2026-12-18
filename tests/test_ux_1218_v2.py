"""12/18 v2 수정: 내 활동(방문 상점·명소·영수증·리뷰), 사장님 리뷰, 월렛 '내 카드', 인증 팝업, 정보 위치."""
from pathlib import Path

from fastapi.testclient import TestClient
from sqlmodel import Session, select

from app import userapp as ua
from app.main import app
from app.models import PayCard, TransitCard, User
from tests.test_flow import client  # noqa: F401
from tests.test_users import _submit

ROOT = Path(__file__).resolve().parents[1]


def _me(c):
    with Session(c.engine) as s:
        return s.exec(select(User).where(User.token == c.cookies.get("siso_uid"))).one()


def test_me_links_to_visited_stores_spots_receipts_reviews(client):  # noqa: F811
    client.get("/")
    rid = _submit(client, 3, "55550001")
    client.post("/store/3/review", data={"rating": 4, "text": "골목이 조용하고 좋아요"})
    assert client.post("/api/spot-checkin", json={"spot_id": 23, "qr": ua.spot_qr(23), "demo_location": True}).json()["ok"]
    t = client.get("/app/me").text
    assert 'href="/store/3"' in t  # 방문한 상점 → 점포 페이지
    assert 'href="/app/spots/23"' in t  # 방문한 명소 → 명소 페이지
    assert f'href="/receipt/{rid}"' in t and "승인 대기" in t  # 내 영수증
    assert "골목이 조용하고 좋아요" in t and 'href="/store/3#reviews"' in t  # 내 리뷰
    for anchor in ("#places", "#spots", "#receipts", "#myreviews"):
        assert f'href="{anchor}"' in t


def test_owner_sees_own_store_reviews(client):  # noqa: F811
    client.get("/")
    _submit(client, 2, "55550002")
    client.post("/store/2/review", data={"rating": 5, "text": "사장님 친절해요"})
    t = client.get("/owner?store=2").text
    assert "우리 가게 리뷰" in t and "사장님 친절해요" in t and 'href="#reviews"' in t
    assert "사장님 친절해요" not in client.get("/owner?store=1").text  # 다른 가게 리뷰는 안 보임


def test_wallet_one_card_form_with_kind_dropdown(client):  # noqa: F811
    t = client.get("/wallet").text
    assert t.index('id="cards"') < t.index('id="hotdeals"')  # 쿠폰 블럭 위
    # 12/18 v9: 교통카드 등록은 뺐다(결제 카드만)
    assert 'name="kind" value="pay"' in t and '<option value="transit"' not in t
    assert 'action="/wallet/transit/card"' not in t and t.count('action="/wallet/card"') == 1
    r = client.post("/wallet/card", data={"kind": "transit", "company": "티머니", "nickname": "출근", "last4": "4321"},
                    follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].endswith("#cards") and "err=" in r.headers["location"]
    client.post("/wallet/card", data={"kind": "pay", "company": "신한카드", "last4": "1234"})
    bad = client.post("/wallet/card", data={"kind": "pay", "company": "티머니", "last4": "1111"}, follow_redirects=False)
    assert "err=" in bad.headers["location"]  # 종류와 카드사가 안 맞으면 거절
    full = client.post("/wallet/card", data={"kind": "transit", "company": "티머니", "last4": "1234567812345678"},
                       follow_redirects=False)
    assert "err=" in full.headers["location"]
    me = _me(client)
    with Session(client.engine) as s:
        assert not s.exec(select(TransitCard).where(TransitCard.user_id == me.id)).all()
        assert [c.last4 for c in s.exec(select(PayCard).where(PayCard.user_id == me.id)).all()] == ["1234"]
    t = client.get("/wallet").text
    cards = t[t.index('id="cards"'):t.index('id="hotdeals"')]
    assert "****4321" not in cards and "****1234" in cards and "자동 차감" not in cards
    with Session(client.engine) as s:
        cid = s.exec(select(PayCard).where(PayCard.user_id == me.id)).one().id
    r = client.post(f"/pay/card/{cid}/delete", data={"back": "wallet"}, follow_redirects=False)
    assert r.headers["location"].startswith("/wallet") and r.headers["location"].endswith("#cards")


def test_checkin_popup_and_hint_position(client):  # noqa: F811
    t = client.get("/verify").text
    assert 'id="donePop"' in t and "SisoDone.open" in t and "관람 인증되었어요" in t
    assert 'id="donePop"' in client.get("/app/spots/23").text
    js = (ROOT / "app/static/hints.js").read_text(encoding="utf-8")
    assert "toBottom" in js and "data-hint-end" in js
    home = client.get("/").text
    assert 'class="home-event-copy" data-hint-end' in home and 'class="home-event-image"' in home
    css = (ROOT / "app/static/css/explore.css").read_text(encoding="utf-8")
    assert ".home-event-image { display: none; }" not in css  # 휴대폰에서도 관람지 사진
