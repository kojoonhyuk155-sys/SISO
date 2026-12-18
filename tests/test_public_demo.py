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
    assert "시소 홈" in page and "3분 체험" not in page
    assert client.get("/ops").status_code == 200  # 노트북(localhost) 운영 그대로


def test_healthz(client):  # noqa: F811
    assert client.get("/healthz").json() == {"ok": True}


def test_root_is_demo_guide(client, pub):  # noqa: F811
    page = client.get("/").text
    for s in ("3분 체험", "고객 앱", "사장님 화면", "카운터", "운영 보조", "EVENT_01", "결제·택시 호출·따릉이 대여는 실제로 이루어지지 않아요", "내 체험 처음부터"):
        assert s in page
    assert 'target="_top" href="/counter' in page  # 사장님 화면은 휴대폰 틀 밖에서
    assert 'href="/customer"' in client.get("/", headers=MOBILE).text
    assert client.get("/?src=home", follow_redirects=False).headers["location"] == "/customer"
    home = client.get("/customer").text
    assert "3분 체험" in home and "/verify?code=EVENT_01" in home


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
    show = client.get(f"/pay/show/{code}").text
    assert "카운터에서 결제해 보기" in show and "/demo/counter-try" in show and 'value="500"' in show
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
