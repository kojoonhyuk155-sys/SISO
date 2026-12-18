"""공개 시연 모드(PUBLIC_DEMO=1): 시연 안내 첫 화면, 운영 읽기 전용, 내 체험 처음부터, 혼자서 결제 끝까지, 상한, /healthz."""
from datetime import datetime

import pytest
from sqlmodel import Session, select

from app import pay as sp
from app import public
from app.models import Checkin, Ledger, Receipt, User
from tests.test_pamphlet_qr import client  # noqa: F401  (127.0.0.1 접속: 공개 모드면 localhost도 믿지 않아야 함)

MOBILE = {"user-agent": "Mozilla/5.0 (Linux; Android 14) Mobile"}


@pytest.fixture
def pub(monkeypatch):
    monkeypatch.setenv("PUBLIC_DEMO", "1")


def _me(client):  # noqa: F811
    with Session(client.engine) as s:
        return s.exec(select(User).order_by(User.id.desc())).first()


def test_off_by_default_root_is_customer_app(client, monkeypatch):  # noqa: F811
    monkeypatch.delenv("PUBLIC_DEMO", raising=False)
    page = client.get("/").text
    assert "<h1>Home</h1>" in page and "3분 체험" not in page
    assert client.get("/ops").status_code == 200  # 노트북(localhost) 운영 그대로


def test_healthz(client):  # noqa: F811
    assert client.get("/healthz").json() == {"ok": True}


def test_root_is_start_buttons(client, pub):  # noqa: F811
    """공개 주소 첫 화면: 로고 + 들어가기 버튼 4개 + 작은 안내 한 줄. 설명 문단·체험 순서·왜 SISO인가는 없음."""
    for headers in ({}, MOBILE):
        page = client.get("/", headers=headers).text
        for s in ('href="/customer"', "고객 앱으로 들어가기", 'href="/owner?store=1"', "사장님으로 들어가기",
                  'href="/counter?store=1"', "카운터로 들어가기", 'href="/ops?tab=perf"', "운영 화면 보기",
                  "결제·택시 호출·따릉이 대여는 실제로 이루어지지 않아요", "처음이라면 여기부터"):
            assert s in page, s
        for s in ("3분 체험", "샘플 인증", "왜 SISO인가", "내 체험 처음부터", "로그인 없이", "넓은 화면으로 보기"):
            assert s not in page, s
    assert client.get("/?src=home", follow_redirects=False).headers["location"] == "/customer"
    # 고객 앱은 휴대폰에서 보는 화면 그대로: 공개 전용 띠·버튼·박스 없음
    home = client.get("/customer").text
    for s in ("3분 체험", "/verify?code=EVENT_01", "내 체험 처음부터", "/demo/restart", "pub-back"):
        assert s not in home, s
    # 사장님·카운터·운영에는 작은 '← 처음으로'
    for u in ("/owner?store=1", "/counter?store=1", "/ops?tab=perf"):
        assert 'class="pub-back" href="/"' in client.get(u).text, u
    assert "3분 체험" in client.get("/guide").text  # 예전 안내는 주소로만


def test_local_root_and_staff_unchanged(client, monkeypatch):  # noqa: F811
    monkeypatch.delenv("PUBLIC_DEMO", raising=False)
    assert "고객 앱으로 들어가기" not in client.get("/").text
    assert "pub-back" not in client.get("/owner?store=1").text


def test_one_device_flow_with_start_buttons(client, pub):  # noqa: F811
    """한 기기 체험: 행사 코드 입력 → 결제 코드 → (다른 탭) 카운터 금액 입력·코드 입력 → 결제 완료,
    영수증 → (다른 탭) 사장님 승인 → 적립 완료."""
    client.get("/customer")
    assert client.post("/api/checkin", json={"qr": "EVENT_01"}).json()["reward"] == 500
    code = client.post("/pay/code", follow_redirects=False).headers["location"].rsplit("/", 1)[1]
    show = client.get(f"/pay/show/{code}").text
    assert "카운터에서 결제해 보기" not in show and "/demo/counter-try" not in show
    r = client.post("/counter/direct", data={"store": 1, "amount": "500"}, follow_redirects=False)
    order = int(r.headers["location"].split("order=")[1].split("&")[0])
    assert client.get("/counter/api/preview", params={"store": 1, "order": order, "code": code}).json()["ok"]
    assert client.post("/counter/api/approve", data={"store": 1, "order": order, "code": code}).json()["ok"]
    assert client.get(f"/api/pay/code/{code}").json()["state"] == "paid"
    from datetime import datetime as _dt, timedelta as _td
    paid = (_dt.now() - _td(minutes=10)).strftime("%Y-%m-%dT%H:%M")
    loc = client.post("/receipt/submit", data=dict(store_id="9", amount="40000", paid_at=paid, approval_no="ONE-1"),
                      follow_redirects=False).headers["location"]
    rid = int(loc.rstrip("/").rsplit("/", 1)[1])
    assert client.post(f"/owner/receipt/{rid}/approve", data={"back_store": "9"}, follow_redirects=False).status_code in (302, 303)
    assert "적립 완료" in client.get(loc).text


def test_ops_read_only_even_from_localhost(client, pub):  # noqa: F811
    r = client.get("/ops")
    assert r.status_code == 200 and "읽기 전용" in r.text and "시연 조작" not in r.text
    assert client.get("/ops?tab=rules").status_code == 200
    assert client.get("/admin", follow_redirects=False).headers["location"] == "/ops?tab=perf"
    for path, data in [("/admin/reset", {"confirm": "yes"}), ("/ops/scenario", {"action": "end_event"}),
                       ("/admin/rules", {}), ("/ops/adjust", {"user_id": 1, "amount": 99999}),
                       ("/ops/demo-user", {})]:
        assert client.post(path, data=data, headers={"x-forwarded-for": "127.0.0.1"}).status_code == 403


def test_restart_clears_only_my_records(client, pub):  # noqa: F811
    client.get("/customer")
    other = client.post("/api/checkin", json={"qr": "EVENT_02"}).json()
    assert other["reward"] == 500
    other_user = _me(client)
    client.cookies.clear()
    client.get("/customer")
    assert client.post("/api/checkin", json={"qr": "EVENT_01"}).json()["balance"] == 500
    me = _me(client)
    assert me.id != other_user.id
    r = client.post("/demo/restart", follow_redirects=False)
    assert r.headers["location"].startswith("/customer")
    with Session(client.engine) as s:
        assert s.get(User, me.id).balance == 0
        assert not s.exec(select(Checkin).where(Checkin.user_id == me.id)).all()
        assert not s.exec(select(Ledger).where(Ledger.user_id == me.id)).all()
        assert s.get(User, other_user.id).balance == 500  # 다른 사람 그대로
        assert s.exec(select(Checkin).where(Checkin.user_id == other_user.id)).all()
    # 다시 인증하면 처음처럼 적립
    assert client.post("/api/checkin", json={"qr": "EVENT_01"}).json()["reward"] == 500


def test_solo_payment_through_counter(client, pub):  # noqa: F811
    client.get("/customer")
    client.post("/api/checkin", json={"qr": "EVENT_01"})
    r = client.post("/pay/code", follow_redirects=False)
    code = r.headers["location"].rsplit("/", 1)[1]
    # 카드(모의)가 없으면 큰 금액을 넣어도 가진 시소 안에서 결제
    r = client.post("/demo/counter-try", data={"code": code, "amount": "32000"}, follow_redirects=False)
    order = int(r.headers["location"].split("order=")[1].split("&")[0])
    with Session(client.engine) as s:
        assert s.get(sp.CounterOrder, order).total == 500
    r = client.post("/demo/counter-try", data={"code": code, "amount": "500"}, follow_redirects=False)
    loc = r.headers["location"]
    assert loc.startswith(f"/counter?store={public.TRY_STORE_ID}&tab=pay&order=") and f"code={code}" in loc
    counter = client.get(loc).text
    assert "codeIn" in counter and "URLSearchParams(location.search).get('code')" in counter
    order = int(loc.split("order=")[1].split("&")[0])
    pv = client.get("/counter/api/preview", params={"store": public.TRY_STORE_ID, "order": order, "code": code}).json()
    assert pv["ok"] and pv["siso"] == 500
    a = client.post("/counter/api/approve", data={"store": public.TRY_STORE_ID, "order": order, "code": code}).json()
    assert a["ok"]
    assert client.get(f"/api/pay/code/{code}").json()["state"] == "paid"
    # 남의 코드로는 못 연다
    client.cookies.clear()
    assert client.post("/demo/counter-try", data={"code": code}).status_code == 404


def test_caps(client, pub, monkeypatch):  # noqa: F811
    r = client.post("/counter/direct", data={"store": 1, "amount": str(public.MAX_AMOUNT + 1)}, follow_redirects=False)
    assert "err=" in r.headers["location"]
    client.get("/customer")
    now = datetime.now().replace(microsecond=0).isoformat()
    r = client.post("/receipt/submit", data={"store_id": 1, "amount": str(public.MAX_AMOUNT + 1),
                                              "approval_no": "99887766", "paid_at": now}, follow_redirects=False)
    with Session(client.engine) as s:
        assert not s.exec(select(Receipt).where(Receipt.approval_no == "99887766")).all()
    monkeypatch.setattr(public, "MAX_RECEIPTS_PER_DAY", 1)
    client.post("/receipt/submit", data={"store_id": 1, "amount": "20000", "approval_no": "11112222", "paid_at": now})
    client.post("/receipt/submit", data={"store_id": 2, "amount": "20000", "approval_no": "33334444", "paid_at": now})
    with Session(client.engine) as s:
        assert len(s.exec(select(Receipt).where(Receipt.user_id == _me(client).id)).all()) == 1


def test_no_raw_data_needed():
    from pathlib import Path
    from app import seed as sd
    src = Path(sd.__file__).read_text(encoding="utf-8")
    assert "data/raw" not in src and "\"raw\"" not in src


APP = {"user-agent": "Mozilla/5.0 (Linux; Android 14; wv) Mobile SISOApp/1.0.4 (customer)"}


def test_public_install_serves_apks_without_laptop_link(client, pub):  # noqa: F811
    """공개 주소에서도 앱 1.0.4를 받는다. 앱 기본 서버가 공개 서버라 노트북 자동 설정 링크는 없다."""
    from app import install as inst
    page = client.get("/install", headers=MOBILE).text
    assert "siso-customer://setup" not in page and "노트북 서버로 연결" not in page
    assert "siso-demo.onrender.com" in page and 'href="/install/customer.apk"' in page
    if inst.apk_path("customer"):  # 저장소에 넣은 APK가 있으면 실제로 내려받힌다
        r = client.get("/install/customer.apk")
        assert r.status_code == 200 and r.headers["content-type"] == "application/vnd.android.package-archive"
    assert 'href="/install"' in client.get("/").text  # 시작 화면의 '안드로이드 앱 받기'


def test_laptop_install_keeps_optional_laptop_link(client, monkeypatch):  # noqa: F811
    monkeypatch.delenv("PUBLIC_DEMO", raising=False)
    page = client.get("/install", headers=MOBILE).text
    assert "노트북 서버로 연결" in page and "공개 서버" in page


def test_app_and_web_share_data_on_public_server(client, pub):  # noqa: F811
    """앱(UA SISOApp)과 웹 공개 링크가 같은 서버·같은 데이터: 앱 고객의 결제 코드를 웹 카운터가 결제하면 앱에 결제 완료."""
    client.get("/customer", headers=APP)
    assert client.post("/api/checkin", json={"qr": "EVENT_01"}, headers=APP).json()["reward"] == 500
    code = client.post("/pay/code", headers=APP, follow_redirects=False).headers["location"].rsplit("/", 1)[1]
    app_cookies = dict(client.cookies)
    client.cookies.clear()  # 다른 기기(웹 브라우저)의 카운터
    page = client.get("/counter?store=1").text
    assert 'class="pub-back"' in page
    r = client.post("/counter/direct", data={"store": 1, "amount": "500"}, follow_redirects=False)
    order = int(r.headers["location"].split("order=")[1].split("&")[0])
    assert client.post("/counter/api/approve", data={"store": 1, "order": order, "code": code}).json()["ok"]
    client.cookies.clear()
    for k, v in app_cookies.items():
        client.cookies.set(k, v)
    assert client.get(f"/api/pay/code/{code}", headers=APP).json()["state"] == "paid"
    # 앱 안 사장님·카운터 화면에는 '← 처음으로'가 없다
    assert 'class="pub-back"' not in client.get("/owner?store=1", headers={"user-agent": APP["user-agent"].replace("customer", "owner")}).text


def test_pc_phone_frame_bridges(client, pub):  # noqa: F811
    """PC 휴대폰 틀 왼쪽(앱 밖)에만 '카운터에서 결제 받기'·'사장님 화면에서 승인하기' 안내가 있고, 앱 화면에는 없다."""
    page = client.get("/phone?u=/customer").text
    for s in ('id="bridgePay"', 'action="/demo/counter-try"', 'id="bridgeOwner"', "사장님 화면에서 승인하기", "시연 보조 버튼", "원래 기능은", 'id="bridgeVerify"', "행사 코드 입력"):
        assert s in page, s
    code = client.post("/pay/code", follow_redirects=False).headers["location"].rsplit("/", 1)[1]
    show = client.get(f"/pay/show/{code}").text
    assert f'data-code="{code}"' in show and "/demo/counter-try" not in show
