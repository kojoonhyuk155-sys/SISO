"""12/18 v9: 핫딜 정가 구간 할인율, 시소몰·숙박 시소 30%, 숙박 예약, 모으기·쓰기 분류, 관람 QR 행사 배너,
페이백률 근거, 교통카드 충전 삭제, QR·영수증 찍어 보기(/kit)."""
from datetime import datetime, timedelta

from sqlmodel import Session, select

from app import growth as gr
from app import stay as st
from app.models import Ledger, StayBooking, User
from tests.test_flow import client  # noqa: F401


def _me(client):  # noqa: F811
    with Session(client.engine) as s:
        return s.exec(select(User)).all()[-1]


def _give(client, n):  # noqa: F811
    with Session(client.engine) as s:
        u = s.exec(select(User)).all()[-1]
        u.balance = n
        s.add(u)
        s.commit()


def test_hotdeal_bands_follow_table():
    assert gr.hotdeal_max_off_bp(2_000) == 4_000 and gr.hotdeal_max_off_bp(5_000) == 3_500
    assert gr.hotdeal_max_off_bp(10_000) == 3_000 and gr.hotdeal_max_off_bp(15_000) == 2_500
    assert gr.hotdeal_max_off_bp(3_500) == 3_750 and gr.hotdeal_max_off_bp(7_500) == 3_250
    assert gr.hotdeal_max_off_bp(1_000) == 4_000 and gr.hotdeal_max_off_bp(30_000) == 2_500
    for d in gr.HOTDEALS:  # 실제 할인율은 그 정가의 최대 할인율을 넘지 않는다(10시소 올림)
        off = (1 - d["siso"] / d["list_price"]) * 10_000
        assert off <= d["max_off_bp"] + 0.01 and d["siso"] % 10 == 0
    assert gr.hotdeal_price(2_000) == 1_200 and gr.hotdeal_price(12_000) == 8_640


def test_hotdeal_page_hides_band_table(client):  # noqa: F811
    """12/19: 정가 구간별 할인율 표는 화면에 보이지 않게(가격 계산에만 쓴다)."""
    t = client.get("/app/hotdeal").text
    assert "정가 구간별" not in t and "40% → 35%" not in t and "1,200시소" in t


def test_stay_book_split_and_cancel(client):  # noqa: F811
    client.get("/customer")
    t = client.get("/app/stay").text
    assert "늦게까지 놀고, 근처에서 묵기" in t and "낙산 성곽 한옥스테이" in t and "시소 최대 <b>35,700</b>" in t
    client.post("/wallet/card", data={"kind": "pay", "company": "신한카드", "last4": "1234"})
    _give(client, 100_000)
    tomorrow = (datetime.now() + timedelta(days=1)).date()
    d = client.get(f"/app/stay/st-03?day={tomorrow}&nights=2&guests=2").text
    assert "238,000원" in d and "71,400" in d and "166,600원" in d
    r = client.post("/app/stay/st-03/book", data={"day": str(tomorrow), "nights": 2, "guests": 2, "use": "max"},
                    follow_redirects=False)
    assert r.headers["location"].startswith("/wallet/stay/")
    with Session(client.engine) as s:
        b = s.exec(select(StayBooking)).one()
        assert (b.total, b.siso, b.card, b.fee) == (238_000, 71_400, 166_600, 23_800) and b.code.startswith("ST")
        assert s.exec(select(Ledger).where(Ledger.kind == "stay")).one().amount == -71_400
    assert _me(client).balance == 100_000 - 71_400
    page = client.get(r.headers["location"]).text
    assert "예약 확정" in page and "71,400시소" in page
    assert "낙산 성곽 한옥스테이" in client.get("/wallet").text
    with Session(client.engine) as s:
        rv = gr.revenue(s)
        assert rv["stay_count"] == 1 and rv["stay_fee"] == 23_800
    client.post(r.headers["location"].split("?")[0] + "/cancel")
    with Session(client.engine) as s:
        assert s.exec(select(StayBooking)).one().status == "cancelled"
        assert s.exec(select(Ledger).where(Ledger.kind == "stay_refund")).one().amount == 71_400


def test_stay_siso_capped_by_balance(client):  # noqa: F811
    client.get("/customer")
    client.post("/wallet/card", data={"kind": "pay", "company": "신한카드", "last4": "1234"})
    _give(client, 10_000)
    r = client.post("/app/stay/st-01/book", data={"day": str(datetime.now().date()), "nights": 1, "guests": 2,
                                                  "use": "max"}, follow_redirects=False)
    with Session(client.engine) as s:
        b = s.exec(select(StayBooking)).one()
        assert b.siso == 10_000 and b.card == 49_000 and b.total == 59_000
        assert s.exec(select(User)).all()[-1].balance == 0
    assert "체크인 당일" in client.post(r.headers["location"].split("?")[0] + "/cancel").text  # 당일은 앱에서 취소 불가
    assert st.MAX_NIGHTS == 3


def test_use_and_earn_hubs_and_tabs(client):  # noqa: F811
    u = client.get("/app/use").text
    for w in ("가게에서 결제", "할인 상품 사기", "예약하기", "집까지 이동", "시소 30%까지", "숙박 예약", "따릉이"):
        assert w in u
    e = client.get("/app/earn").text
    for w in ("관람 QR 인증", "영수증 인증", "야경명소 방문", "오늘 서울 행사"):
        assert w in e
    h = client.get("/customer").text
    assert "<h1>Home</h1>" in h and 'href="/app/use#book"' in h and "따릉이·교통카드" not in h


def test_event_banner_api(client):  # noqa: F811
    client.get("/customer")
    d = client.get("/api/event?qr=EVENT_01").json()
    assert d["ok"] and d["name"] == "야간경제 해커톤 박람회" and d["demo"] and d["reward"] == 500 and d["program"]
    d = client.get("/api/event?qr=SISO-DDP-SEOULLIGHT").json()
    assert d["ok"] and d["name"] == "서울라이트 DDP" and not d["demo"] and d["radius_m"] == 1000
    assert client.get("/api/event?qr=nope").status_code == 400
    v = client.get("/verify").text
    assert 'id="evWrap"' in v and "인증 완료하기" in v


def test_payback_basis_on_map_and_store(client):  # noqa: F811
    client.get("/customer")
    m = client.get("/app/map").text
    assert "근거 보기" in m and 'id="regBasisWrap"' in m and "서울 실시간 도시데이터" in m and "상권분석서비스" in m
    assert "근거 · 기본" not in m  # 12/19: 지역 줄마다 펼쳐 두지 않고 접어 둔다
    s = client.get("/store/3").text
    assert "페이백률 근거" in s and "S(한산 점수) = 0.5×A + 0.3×B + 0.2×C" in s and "A 야간 매출" in s


def test_kit_page(client):  # noqa: F811
    k = client.get("/kit").text
    assert "EVENT_01" in k and "SISO-DDP-SEOULLIGHT" in k and "SISO-SPOT-32" in k and "<svg" in k
    assert "receipt-store3.png" in k and "시장전집 3 카드 영수증" in k and 'href="/customer" target="_blank"' in k
    assert "EVENT_02" in k and "EVENT_03" in k and "서울한강 불꽃놀이" in k and "SEOUL HAN RIVER FIREWORKS" in k
    assert client.get("/static/images/receipt-store3.png").status_code == 200
    assert client.get("/static/images/receipt-store3-public.png").status_code == 200


def test_event_qr_needs_no_location(client):  # noqa: F811
    """12/18 v9: 관람 QR 인증은 위치 확인 없이 QR만으로."""
    client.get("/customer")
    v = client.get("/verify").text
    assert "위치 확인은 하지 않아요" in v and "내 위치로 확인" not in v and "행사장 위치로 인증" not in v and 'id="evbGo"' in v
    r = client.post("/api/checkin", json={"qr": "SISO-DDP-SEOULLIGHT"}).json()  # 좌표 없이
    assert r["ok"] and r["reward"] == 500
    far = client.post("/api/checkin", json={"qr": "SISO-DDP-SEOULLIGHT", "lat": 35.1, "lng": 129.0}).json()  # 부산
    assert far["ok"]


def test_mall_tier_ratios(client):  # noqa: F811
    """12/18 v9-2: 노출 등급별 시소 사용 비율 - 타임딜·메인 특가 30%, 추천·기획전 10~20%, 일반 등록 0% 이상(시연 5%)."""
    by = {m["key"]: m for m in gr.MALL_ITEMS}
    assert by["m-01"]["tier"] == "time" and by["m-01"]["siso_bp"] == 3_000
    assert {by["m-02"]["siso_bp"], by["m-03"]["siso_bp"]} == {2_000, 1_000}
    assert by["m-04"]["tier"] == "basic" and by["m-04"]["siso_bp"] == 500
    for m in gr.MALL_ITEMS:  # 등급 범위 안
        lo, hi = {"time": (3_000, 10_000), "pick": (1_000, 2_000), "basic": (0, 999)}[m["tier"]]
        assert lo <= m["siso_bp"] <= hi
    client.get("/customer")
    client.post("/wallet/card", data={"kind": "pay", "company": "신한카드", "last4": "1234"})
    _give(client, 50_000)
    page = client.get("/app/mall").text
    assert "등급별 시소 사용 비율" not in page and "추천·기획전" in page and "시소 30%까지" in page and "시소 5%까지" in page
    assert page.index("원두 드립백") < page.index("핸드크림")  # 타임딜이 위
    client.post("/app/mall/m-01/buy")
    client.post("/app/mall/m-03/buy")
    from app.models import MallOrder
    with Session(client.engine) as s:
        o = {x.item_key: x for x in s.exec(select(MallOrder)).all()}
        assert (o["m-01"].siso, o["m-01"].card) == (2_070, 4_830)
        assert (o["m-03"].siso, o["m-03"].card) == (890, 8_010)


def test_review_photo_by_camera(client):  # noqa: F811
    """12/19: 리뷰를 남겼으면 리뷰 화면을 카메라로 찍어 올리고, 사장님 화면에서 본다."""
    client.get("/customer")
    t = client.get("/receipt").text
    assert 'name="review_photo"' in t and 'capture="environment"' in t
    png = b"\x89PNG\r\n\x1a\n" + b"0" * 64
    r = client.post("/receipt/ocr", data={"store_id": 3, "crew_size": 1},
                    files={"photo": ("r.jpg", b"jpgdata", "image/jpeg"), "review_photo": ("review.png", png, "image/png")})
    assert r.status_code == 200 and 'name="review_photo" value="' in r.text and "리뷰 사진" in r.text
    import re
    name = re.search(r'name="review_photo" value="([^"]+)"', r.text).group(1)
    form = {"store_id": "3", "amount": "40000", "approval_no": "55554444", "paid_at": datetime.now().strftime("%Y-%m-%dT%H:%M"),
            "crew_size": "1", "review_photo": name}
    r = client.post("/receipt/submit", data=form, follow_redirects=False)
    assert r.status_code == 303
    from app.models import Receipt
    with Session(client.engine) as s:
        rc = s.exec(select(Receipt)).one()
        assert rc.review_photo == name and rc.wrote_review
    assert name in client.get("/owner?store=3").text


def test_no_demo_word_on_customer_screens(client):  # noqa: F811
    """12/19: 실제 서비스처럼 고객 화면에 '시연'이 보이지 않는다."""
    client.get("/customer")
    for path in ("/customer", "/wallet", "/pay", "/verify", "/receipt", "/app/use", "/app/mall", "/app/stay", "/kit"):
        page = client.get(path).text
        assert "시연" not in page, path
    from app import services as sv
    assert "시연" not in sv.START_CARD_INFO["nickname"]
