"""고객 앱 상태 배지 · 시소 페이 · 가게 쿠폰 · 사장님 카운터(모두 시연용 모의 결제)."""
from app import payback as pb
from tests.test_flow import client  # noqa: F401


def test_rate_tier_thresholds():
    assert pb.rate_tier(500, False)["label"] == "기본"        # 기본 4% + 1%p
    assert pb.rate_tier(550, False)["label"] == "좋음"        # +1.5%p
    assert pb.rate_tier(700, False)["label"] == "아주 좋음"   # +3%p
    t = pb.rate_tier(900, False, after_bp=200)               # 관람 후 가산은 등급에서 빼고 태그로
    assert t["label"] == "아주 좋음" and t["after"] and t["cap_bp"] == pb.CAP_AFTER_BP
    assert pb.rate_tier(1100, False, after_bp=500)["cap_bp"] == pb.CAP_LINKED_BP
    assert pb.rate_tier(400, False)["example"] == 1600       # 4만 원 × 4%


def test_rate_badges_on_screens(client):  # noqa: F811
    home = client.get("/").text
    assert 'class="tier tier-' not in home and "상태 기준(가안)" not in home and "TIER_SHORT" not in home
    assert client.post("/api/checkin", json={"qr": "SISO-DDP-SEOULLIGHT", "demo_location": True}).json()["ok"]
    verified = client.get("/customer").text
    assert 'id="countdown"' in verified
    assert "tier-after" not in verified and "애프터 포함" not in verified
    store = client.get("/store/1").text
    assert 'class="tier tier-' in store and "4만 원 쓰면 약" in store
    assert 'class="tier tier-' in client.get("/owner?store=1").text


# ── 시소 페이 · 쿠폰 · 카운터 ─────────────────────────────
from datetime import datetime, timedelta  # noqa: E402

from sqlmodel import Session, select  # noqa: E402

from app import pay as sp  # noqa: E402
from app.models import Coupon, CounterOrder, Ledger, PayCode, Payment, Receipt, Store, User  # noqa: E402


def _me(client, balance=None):  # noqa: F811
    client.get("/")
    with Session(client.engine) as s:
        u = s.exec(select(User).order_by(User.id.desc())).first()
        if balance is not None:
            u.balance = balance
            s.add(u)
            s.commit()
        return u.id


def _open(client, path):  # noqa: F811
    r = client.post(path, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/pay/show/"), r.headers.get("location")
    return r.headers["location"].rsplit("/", 1)[1]


def _order(client, store, amount):  # noqa: F811
    r = client.post("/owner/counter/direct", data={"store": store, "amount": str(amount)}, follow_redirects=False)
    return int(r.headers["location"].split("order=")[1].split("&")[0])


def test_siso_pay_split_payback_and_one_time(client):  # noqa: F811
    uid = _me(client, 5000)
    client.post("/pay/card", data={"company": "신한카드", "nickname": "생활비", "last4": "1234"})
    code = _open(client, "/pay/code")
    assert len(code) == 12 and "<svg" in client.get(f"/pay/show/{code}").text
    oid = _order(client, 1, 12000)
    pv = client.get(f"/owner/counter/api/preview?store=1&order={oid}&code={code}").json()
    assert pv["ok"] and pv["siso"] == 5000 and pv["card"] == 7000 and "1234" in pv["card_label"]
    with Session(client.engine) as s:  # 미리 보기만으로는 아무것도 빠지지 않는다
        assert s.get(User, uid).balance == 5000
    a = client.post("/owner/counter/api/approve", data={"store": 1, "order": oid, "code": code}).json()
    assert a["ok"]
    again = client.post("/owner/counter/api/approve", data={"store": 1, "order": oid, "code": code})
    assert again.status_code == 400  # 같은 코드는 두 번 승인 불가
    with Session(client.engine) as s:
        p = s.get(Payment, a["payment"])
        r = s.get(Receipt, p.receipt_id)
        assert p.siso == 5000 and p.card == 7000 and r.amount == 7000 and r.status == "approved"  # 페이백은 카드 부분만
        u = s.get(User, uid)
        assert u.balance == r.siso + r.multi_bonus  # 5,000 다 쓰고 카드 부분 페이백만 남음
        assert s.get(CounterOrder, oid).status == "paid"
        memos = [l.memo for l in s.exec(select(Ledger).where(Ledger.user_id == uid)).all()]
        assert any(m.startswith("시소 페이") for m in memos)
    st = client.get(f"/api/pay/code/{code}").json()
    assert st["state"] == "paid" and st["card"] == 7000


def test_code_expiry_and_insufficient(client):  # noqa: F811
    _me(client, 1000)
    code = _open(client, "/pay/code")
    oid = _order(client, 1, 5000)
    r = client.get(f"/owner/counter/api/preview?store=1&order={oid}&code={code}").json()
    assert not r["ok"] and "카드" in r["message"]  # 시소 모자라고 카드 없음 → 거절
    with Session(client.engine) as s:
        pc = s.exec(select(PayCode).where(PayCode.code == code)).one()
        pc.expires_at = datetime.now() - timedelta(seconds=1)
        s.add(pc)
        s.commit()
    r = client.get(f"/owner/counter/api/preview?store=1&order={oid}&code={code}").json()
    assert not r["ok"] and "만료" in r["message"]
    # 고객이 직접 만드는 가게 쿠폰은 없앴다: 만들기 주소·폼·안내가 없다
    assert client.post("/wallet/coupon", data={"store_id": 1, "amount": "3000"}).status_code in (404, 405)
    page = client.get("/wallet").text
    assert "쿠폰 만들기" not in page and 'action="/wallet/coupon"' not in page and 'id="coupons"' not in page
    assert "가게 쿠폰" not in client.get("/app/use").text


def test_coupon_hold_store_limit_split_and_cancel(client):  # noqa: F811
    uid = _me(client, 4000)
    with Session(client.engine) as s:  # 예전에 만든 쿠폰(만들기 화면은 없앰)도 카운터에서 계속 쓸 수 있다
        sp.create_coupon(s, s.get(User, uid), s.get(Store, 1), 3000)
    with Session(client.engine) as s:
        c = s.exec(select(Coupon).where(Coupon.user_id == uid)).one()
        u = s.get(User, uid)
        assert u.balance == 4000 and sp.available(s, u) == 1000  # 만들 때는 예약만
        cid = c.id
    code = _open(client, f"/wallet/coupon/{cid}/open")
    other = _order(client, 2, 10000)
    r = client.get(f"/owner/counter/api/preview?store=2&order={other}&code={code}").json()
    assert not r["ok"] and "전용" in r["message"]  # 다른 가게에서는 못 씀
    oid = _order(client, 1, 10000)
    a = client.post("/owner/counter/api/approve", data={"store": 1, "order": oid, "code": code}).json()
    assert a["ok"]
    with Session(client.engine) as s:
        o = s.get(CounterOrder, oid)
        assert o.paid == 3000 and o.status != "paid" and s.get(User, uid).balance == 1000
        assert s.get(Coupon, cid).status == "used"
        assert s.get(Payment, a["payment"]).receipt_id is None  # 시소로만 낸 결제엔 페이백 없음
    client.post("/owner/counter/pay-other", data={"store": 1, "order": oid, "method": "cash"})  # 분할: 남은 7,000 현금
    with Session(client.engine) as s:
        assert s.get(CounterOrder, oid).status == "paid"
    client.post(f"/owner/counter/payment/{a['payment']}/cancel", data={"store": 1})  # 쿠폰 결제 취소
    with Session(client.engine) as s:
        assert s.get(User, uid).balance == 4000 and s.get(Payment, a["payment"]).status == "cancelled"
        assert s.get(CounterOrder, oid).status == "served"
        assert any(l.memo.startswith("결제 취소") for l in s.exec(select(Ledger).where(Ledger.user_id == uid)).all())


def test_cancel_siso_pay_claws_back_payback(client):  # noqa: F811
    uid = _me(client, 0)
    client.post("/pay/card", data={"company": "현대카드", "last4": "9876"})
    code = _open(client, "/pay/code")
    oid = _order(client, 1, 20000)
    a = client.post("/owner/counter/api/approve", data={"store": 1, "order": oid, "code": code}).json()
    with Session(client.engine) as s:
        assert s.get(User, uid).balance > 0
        rid = s.get(Payment, a["payment"]).receipt_id
    client.post(f"/owner/counter/payment/{a['payment']}/cancel", data={"store": 1})
    with Session(client.engine) as s:
        assert s.get(User, uid).balance == 0 and s.get(Receipt, rid).status == "refunded"


def test_card_form_takes_last4_only_and_no_external_calls(client):  # noqa: F811
    _me(client)
    # 카드 등록은 월렛 '내 카드' 한 곳(교통·결제 종류는 드롭다운)
    page = client.get("/wallet").text
    html = page[page.index('id="cards"'):page.index('id="hotdeals"')]
    import re
    names = set(re.findall(r'<(?:input|select|textarea)[^>]*name="([^"]+)"', html))
    assert names <= {"kind", "company", "nickname", "last4", "on", "back"}, names  # 카드번호·유효기간·CVC·비밀번호 칸 없음
    assert 'type="password"' not in html
    assert 'name="last4"' in html and 'maxlength="4"' in html and "모의" not in html
    assert 'href="/wallet#cards"' in client.get("/pay").text
    r = client.post("/pay/card", data={"company": "신한카드", "last4": "1234567812345678"}, follow_redirects=False)
    assert "err=" in r.headers["location"]
    from pathlib import Path
    src = Path(sp.__file__).read_text(encoding="utf-8")
    for mod in ("requests", "httpx", "urllib", "http.client", "aiohttp"):
        assert f"import {mod}" not in src and f"from {mod}" not in src
    for page in ("/wallet", "/owner/counter?store=1&tab=pay"):
        assert "모의" not in client.get(page).text


def test_counter_tabs_order_waiting_resv(client):  # noqa: F811
    _me(client)
    for tab in ("order", "pay", "resv", "wait"):
        assert client.get(f"/owner/counter?store=1&tab={tab}").status_code == 200
    menu = sp.menu_for(Store(name="x", alley="y", category="주점", lat=0, lng=0, seats=24, quarterly_night_sales=0))
    assert 6 <= len(menu) <= 10
    client.post("/owner/counter/order", data={"store": 1, "table_no": "T2", "q_0": "2", "q_5": "1"})
    page = client.get("/owner/counter?store=1&tab=order").text
    assert "T2" in page and "조리 중" in page
    client.post("/owner/counter/waiting", data={"store": 1, "nickname": "파란 모자", "party_size": 3})
    w = client.get("/owner/counter?store=1&tab=wait").text
    assert "파란 모자" in w and 'name="phone"' not in w and 'type="tel"' not in w
    assert "카운터 열기" in client.get("/owner?store=1").text


def test_table_checkout_combines_orders_and_reopens_them_after_cancel(client):  # noqa: F811
    assert 'id="orderForm"' not in client.get("/counter?store=1").text
    assert 'name="table_no" value="T2"' in client.get("/counter?store=1&table=T2").text
    invalid = client.post("/counter/order", data={"store": 1, "q_0": 1}, follow_redirects=False)
    assert "err=" in invalid.headers["location"]

    for table in ("T2", "T2", "T3"):
        r = client.post("/counter/order", data={"store": 1, "table_no": table, "q_0": 1}, follow_redirects=False)
        assert f"table={table}" in r.headers["location"]
    with Session(client.engine) as s:
        t2 = s.exec(select(CounterOrder).where(CounterOrder.table_no == "T2").order_by(CounterOrder.id)).all()
        total = sum(o.total for o in t2)
        ids = [o.id for o in t2]
    checkout = client.get("/counter?store=1&tab=pay&table=T2").text
    assert f"{total:,}원" in checkout and all(f"주문 #{oid}" in checkout for oid in ids)

    form = {"store": 1, "table": "T2", "method": "cash"}
    outdated = client.post("/counter/pay-other", data={**form, "due": total - 1}, follow_redirects=False)
    assert "err=" in outdated.headers["location"]
    paid = client.post("/counter/pay-other", data={**form, "due": total}, follow_redirects=False)
    assert "paid=" in paid.headers["location"]
    with Session(client.engine) as s:
        payment = s.exec(select(Payment)).one()
        assert payment.amount == total
        pid = payment.id
        assert all(s.get(CounterOrder, oid).status == "paid" for oid in ids)
        assert s.exec(select(CounterOrder).where(CounterOrder.table_no == "T3")).one().paid == 0
    replay = client.post("/counter/pay-other", data={**form, "due": total}, follow_redirects=False)
    assert "err=" in replay.headers["location"]
    client.post(f"/counter/payment/{pid}/cancel", data={"store": 1})
    with Session(client.engine) as s:
        assert s.get(Payment, pid).status == "cancelled"
        assert all(s.get(CounterOrder, oid).paid == 0 for oid in ids)
    assert f"{total:,}원" in client.get("/counter?store=1&tab=pay&table=T2").text


def test_scanner_is_served_locally(client):  # noqa: F811
    _me(client)
    assert client.get("/static/vendor/html5-qrcode-2.3.8.min.js").status_code == 200
    for page in ("/owner/counter?store=1&tab=pay&order=" + str(_order(client, 1, 1000)), "/verify"):
        html = client.get(page).text
        assert "unpkg.com/html5-qrcode" not in html
