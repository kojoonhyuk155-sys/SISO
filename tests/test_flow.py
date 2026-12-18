"""핵심 동선(인증 → 지도 → 점포 → 영수증 → 승인 → 사용 → 환불)을 화면 요청으로 끝까지 확인한다."""
from datetime import datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine, select

from app import payback as pb
from app.db import get_session
from app.main import app
from app.models import Receipt, Store, User
from app.seed import seed


@pytest.fixture
def client():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    SQLModel.metadata.create_all(engine)
    with Session(engine) as s:
        seed(s)

    def override():
        with Session(engine) as s:
            yield s

    app.dependency_overrides[get_session] = override
    with TestClient(app) as c:
        c.engine = engine
        yield c
    app.dependency_overrides.clear()


def test_core_flow(client):
    assert client.get("/").status_code == 200
    r = client.post("/api/checkin", json={"qr": "WRONG", "demo_location": True})
    assert r.status_code == 400
    r = client.post("/api/checkin", json={"qr": "SISO-DDP-SEOULLIGHT", "demo_location": True})
    assert r.json()["ok"]
    r = client.post("/api/checkin", json={"qr": "SISO-DDP-SEOULLIGHT", "lat": 37.50, "lng": 127.00})
    assert r.json()["ok"]  # 12/18 v9: 관람 인증은 QR만으로(위치 확인 없음)

    assert "지금 페이백률" in client.get("/map").text
    with Session(client.engine) as s:
        store = s.exec(select(Store).where(Store.name == "시장국수 4")).one()
    page = client.get(f"/store/{store.id}").text
    assert "조건 충족 시 페이백률" in page and "페이백률 분해" not in page  # 분해·산식은 영수증 계산 내역의 '자세히 보기'로

    r = client.post("/receipt/ocr", data={"store_id": store.id, "crew_size": 1})
    assert "읽은 내용 확인" in r.text
    form = {"store_id": store.id, "amount": "40,000", "approval_no": "55556666",
            "paid_at": datetime.now().strftime("%Y-%m-%dT%H:%M"), "crew_size": 1, "wrote_review": "true"}
    r = client.post("/receipt/submit", data=form, follow_redirects=False)
    assert r.status_code == 303
    rid = int(r.headers["location"].rsplit("/", 1)[1])
    assert "점주 승인 대기" in client.get(f"/receipt/{rid}").text
    # 같은 승인번호 재제출은 거절
    assert "이미 제출된" in client.post("/receipt/submit", data=form).text

    assert '승인 대기 (전체) <span class="cnt">1</span>' in client.get("/owner").text
    client.post(f"/owner/receipt/{rid}/approve", data={"back_store": ""})
    with Session(client.engine) as s:
        rec = s.get(Receipt, rid)
        user = s.get(User, 1)
        assert rec.status == "approved" and rec.after_applied and rec.siso > 0
        assert rec.siso == 40_000 * rec.rate_bp // 10_000
        assert user.balance == rec.siso + pb.VISIT_SISO  # 관람 적립(행사당 1회) 포함
    assert "적립 완료" in client.get(f"/receipt/{rid}").text

    client.post("/wallet/use", data={"store_id": 1, "amount": 1000})
    with Session(client.engine) as s:
        assert s.get(User, 1).balance == rec.siso + pb.VISIT_SISO - 1000
    assert "할인권" in client.get("/wallet").text

    client.post(f"/owner/receipt/{rid}/refund", data={"back_store": ""})
    with Session(client.engine) as s:
        assert s.get(User, 1).balance == pb.VISIT_SISO - 1000

    r = client.post(f"/owner/store/{store.id}", data={"vacancy": "없음", "reservations": "", "opt_crew": "true"},
                    follow_redirects=False)
    assert r.status_code == 303
    with Session(client.engine) as s:
        st = s.get(Store, store.id)
        assert st.vacancy == "없음" and st.opt_crew and not st.opt_review
