"""시연 운영 보조(/ops)와 교통에 시소 쓰기(모의)."""
from datetime import datetime

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from app.main import app
from app.models import Ledger, OpsLog, TransitCard, User
from tests.test_flow import client  # noqa: F401


@pytest.fixture
def local(client):  # noqa: F811
    """노트북(127.0.0.1)에서 연 것처럼 요청하는 클라이언트(같은 DB)."""
    with TestClient(app, client=("127.0.0.1", 50000)) as c:
        c.engine = client.engine
        yield c


def _user(engine, name=None):
    with Session(engine) as s:
        q = select(User).order_by(User.id.desc())
        if name:
            q = select(User).where(User.name == name)
        return s.exec(q).first()


def test_ops_blocks_other_devices(client):  # noqa: F811
    r = client.get("/ops", follow_redirects=False)
    assert r.status_code == 403
    assert client.post("/ops/adjust", data={"user_id": 1, "amount": "5000"}).status_code == 403
    assert client.post("/ops/scenario", data={"action": "reset", "confirm": "yes"}).status_code == 403


def test_ops_adjust_ledger_and_undo(local):
    page = local.get("/ops").text
    assert "SISO 운영" in page and "노트북 전용" in page and "앱 접속 QR" in page and "<svg" in page
    me = _user(local.engine)
    r = local.post("/ops/adjust", data={"user_id": me.id, "amount": "5,000", "sign": "+", "memo": "시작 잔액"})
    assert r.status_code == 200
    with Session(local.engine) as s:
        u = s.get(User, me.id)
        led = s.exec(select(Ledger).where(Ledger.user_id == me.id)).all()
        assert u.balance == 5000
        assert led[-1].kind == "adjust" and led[-1].memo.startswith("운영 조정") and "시연" not in led[-1].memo
        assert s.exec(select(OpsLog)).first().action == "시소 조정"
    local.post("/ops/undo")
    with Session(local.engine) as s:
        assert s.get(User, me.id).balance == 0
        assert not s.exec(select(Ledger).where(Ledger.kind == "adjust")).all()
    # 잔액보다 많이 빼기는 거절
    assert "뺄 수 없어요" in local.post("/ops/adjust", data={"user_id": me.id, "amount": "100", "sign": "-"}).text


def test_ops_demo_user_join_link(local, client):  # noqa: F811
    r = local.post("/ops/demo-user", data={"name": "심사위원 1"})
    assert "심사위원 1 계정으로 휴대폰 붙이기" in r.text and "/join/" in r.text and ":8443/join/" in r.text
    code = r.text.split("/join/")[1].split("<")[0].split('"')[0]
    j = client.get(f"/join/{code}", follow_redirects=False)
    assert j.status_code == 303
    judge = _user(local.engine, "심사위원 1")
    assert j.cookies.get("siso_uid") == judge.token
    assert client.get("/join/nope", follow_redirects=False).status_code == 410


def test_no_bike_pass_after_pub(client):  # noqa: F811
    me_html = client.get("/wallet").text
    assert "이동에 쓰기" in me_html and 'href="/bike"' in me_html
    me = _user(client.engine)
    with Session(client.engine) as s:
        u = s.get(User, me.id); u.balance = 10_000; s.add(u); s.commit()
    r = client.post("/wallet/transit/pay", data={"item": "bike1"})
    assert "이용권 번호" in r.text or "모의 이용권 번호" in r.text
    client.post("/receipt/submit", data={"store_id": 1, "amount": "30000", "approval_no": "88880000",
                                         "paid_at": datetime.now().strftime("%Y-%m-%dT%H:%M"), "crew_size": 1})
    r = client.post("/wallet/transit/pay", data={"item": "bike2"})
    assert "따릉이는 시소로 결제할 수 없어요" in r.text
    with Session(client.engine) as s:
        assert s.get(User, me.id).balance == 9_000  # 1시간권만 빠짐


def test_card_register_and_ride(client, local):  # noqa: F811
    """12/18 v9: 교통카드 등록·자동 차감·기후동행 충전은 없앴다. 지하철·버스 탑승 발생도 막힌다."""
    client.get("/wallet")
    me = _user(client.engine)
    with Session(client.engine) as s:
        u = s.get(User, me.id); u.balance = 10_000; s.add(u); s.commit()
    r = client.post("/wallet/transit/card", data={"card_type": "티머니", "nickname": "출근", "last4": "4321"})
    assert "기후동행카드 단기권" in r.text
    with Session(client.engine) as s:
        assert not s.exec(select(TransitCard)).all()
    assert "기후동행카드 단기권" in local.post("/ops/scenario", data={"action": "ride", "user_id": me.id, "ride": "subway"}).text
    assert "기후동행카드 단기권" in client.post("/wallet/transit/pay", data={"item": "climate1"}).text
    with Session(client.engine) as s:
        assert s.get(User, me.id).balance == 10_000
    assert "교통 탑승 발생" not in local.get("/ops").text


def test_ops_scenarios(local):
    local.get("/ops")
    me = _user(local.engine)
    assert "관람 QR 인증 완료" in local.post("/ops/scenario", data={"action": "checkin", "user_id": me.id}).text
    assert "승인 대기로" in local.post("/ops/scenario", data={"action": "receipt", "user_id": me.id, "store_id": 1,
                                                          "amount": "40000"}).text
    assert "1건을 모두 승인" in local.post("/ops/scenario", data={"action": "approve_all"}).text
    with Session(local.engine) as s:
        assert s.get(User, me.id).balance > 0
    assert "확인 창" in local.post("/ops/scenario", data={"action": "reset"}).text
