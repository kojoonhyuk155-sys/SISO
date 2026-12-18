"""기기별 이용자 분리와 점주·운영 PIN."""
from datetime import datetime

from fastapi.testclient import TestClient
from sqlmodel import Session, select

from app.main import app
from app.models import Ledger, Receipt, Store, User
from tests.test_flow import client  # noqa: F401  (픽스처 재사용)


def _submit(c, store_id, approval):
    form = {"store_id": store_id, "amount": "40000", "approval_no": approval,
            "paid_at": datetime.now().strftime("%Y-%m-%dT%H:%M"), "crew_size": 1}
    r = c.post("/receipt/submit", data=form, follow_redirects=False)
    return int(r.headers["location"].rsplit("/", 1)[1])


def test_two_devices_do_not_mix(client):  # noqa: F811
    phone_a = client
    phone_b = TestClient(app)  # 쿠키가 따로인 두 번째 기기
    phone_a.get("/")
    phone_b.get("/")
    assert phone_a.cookies.get("siso_uid") != phone_b.cookies.get("siso_uid")

    phone_a.post("/api/checkin", json={"qr": "SISO-DDP-SEOULLIGHT", "demo_location": True})
    rid = _submit(phone_a, 4, "10000001")
    client.post(f"/owner/receipt/{rid}/approve", data={"back_store": ""})

    with Session(client.engine) as s:
        users = s.exec(select(User).order_by(User.id)).all()
        assert [u.name for u in users] == ["방문자 1", "방문자 2"]
        a, b = users
        assert a.balance > 0 and b.balance == 0
        assert s.exec(select(Receipt)).one().user_id == a.id
        assert all(l.user_id == a.id for l in s.exec(select(Ledger)).all())

    # B 기기는 체크인이 없어 애프터가 붙지 않고, A의 내역이 보이지 않는다
    assert "관람 인증하면 +5%p" in phone_b.get("/map").text
    assert "아직 내역이 없어요" in phone_b.get("/wallet").text
    rid_b = _submit(phone_b, 4, "20000002")
    with Session(client.engine) as s:
        rb = s.get(Receipt, rid_b)
        assert rb.user_id == b.id and not rb.after_applied


def test_admin_pin(client, monkeypatch):  # noqa: F811
    monkeypatch.setenv("ADMIN_PIN", "4321")
    r = client.get("/admin", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/pin")
    assert client.post("/admin/reset", follow_redirects=False).status_code == 403  # 휴대폰에서는 운영 조작 불가
    client.post("/pin", data={"pin": "0000", "next": "/owner"})
    assert client.get("/owner", follow_redirects=False).status_code == 303
    client.post("/pin", data={"pin": "4321", "next": "/owner"})
    r = client.get("/admin", follow_redirects=False)
    assert r.status_code == 307 and r.headers["location"] == "/owner"
    assert client.get("/owner").status_code == 200


def test_no_pin_means_open(client, monkeypatch):  # noqa: F811
    monkeypatch.delenv("ADMIN_PIN", raising=False)
    assert client.get("/owner").status_code == 200
