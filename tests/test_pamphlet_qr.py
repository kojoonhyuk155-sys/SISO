"""시연용 팜플렛 3종(EVENT_01~03) 관람 QR: 인증, 완료 화면, 애프터 추천, 운영 화면 종료 버튼."""
from datetime import datetime

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine, select

from app import services as sv
from app.db import get_session
from app.main import app
from app.models import Checkin, Event, Store, User

NAMES = {"EVENT_01": "야간경제 해커톤 박람회", "EVENT_02": "서울한강 불꽃놀이", "EVENT_03": "야간 경복궁 축제"}


@pytest.fixture
def client():
    from app.seed import seed
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
    SQLModel.metadata.create_all(engine)
    with Session(engine) as s:
        seed(s)

    def override():
        with Session(engine) as s:
            yield s

    app.dependency_overrides[get_session] = override
    # /ops 는 노트북에서만 열리므로 127.0.0.1 로 접속
    with TestClient(app, client=("127.0.0.1", 50000)) as c:
        c.engine = engine
        yield c
    app.dependency_overrides.clear()


def _checkin(client, qr, **kw):
    client.get("/customer")
    return client.post("/api/checkin", json={"qr": qr, **kw})


@pytest.mark.parametrize("code", list(NAMES))
def test_each_pamphlet_code_checks_in_without_location(client, code):
    # 위치를 아예 안 보내거나 멀리 있어도(시연 행사는 위치·시간 검사 생략) 인증된다
    r = _checkin(client, code, lat=33.45, lng=126.57)
    d = r.json()
    assert r.status_code == 200 and d["ok"]
    assert d["event"] == NAMES[code] and d["code"] == code and d["demo"] is True
    assert d["stores"], "애프터 추천 제휴점이 비면 안 돼요"
    with Session(client.engine) as s:
        c = s.exec(select(Checkin)).first()
        assert c.qr_code == code and s.get(Event, c.event_id).qr_code == code


@pytest.mark.parametrize("raw", [" event_02 ", "Event_02\n", "EVENT_02"])
def test_case_and_spaces_ignored(client, raw):
    assert _checkin(client, raw).json()["code"] == "EVENT_02"


@pytest.mark.parametrize("bad", ["EVENT_04", "EVENT_1", "https://x/EVENT_01", "", "siso-ddp-seoullight"])
def test_unknown_rejected(client, bad):
    assert _checkin(client, bad, demo_location=True).status_code == 400


def test_existing_ddp_code_unchanged(client):
    assert _checkin(client, "SISO-DDP-SEOULLIGHT", demo_location=True).json()["ok"]
    # 12/18 v9: DDP 도 위치 확인 없이 QR만으로 인증
    assert _checkin(client, "SISO-DDP-SEOULLIGHT", lat=37.50, lng=127.00).json()["ok"]
    assert _checkin(client, "SISO-DDP-SEOULLIGHT").json()["ok"]


@pytest.mark.parametrize("code", list(NAMES))
def test_done_screen_shows_name_id_and_demo_tag(client, code):
    _checkin(client, code)
    page = client.get("/verify").text
    done = page.split('<div id="done">', 1)[1].split("<script", 1)[0]  # 서버가 그린 완료 카드
    assert "관람 인증 완료 ·" in done and NAMES[code] in done and f"<b>{code}</b>" in done and "가상" not in done and "시연" not in done


@pytest.mark.parametrize("code", list(NAMES))
def test_after_applies_to_some_store_for_every_event(client, code):
    _checkin(client, code)
    with Session(client.engine) as s:
        user = s.exec(select(User)).first()
        stores = s.exec(select(Store)).all()
        now = datetime.now()
        after = [st for st in stores if sv.rate_for_store(s, st, user.id, now)[2] is not None]
        assert 1 <= len(after) <= len(stores)
    page = client.get("/app/events").text
    assert NAMES[code] in page and "/store/" in page
    assert client.get("/customer").status_code == 200


def test_ops_end_each_event_now(client):
    page = client.get("/ops").text
    for code in NAMES:
        assert f'value="end_event:{code}"' in page
    r = client.post("/ops/scenario", data={"action": "end_event:EVENT_03"}, follow_redirects=False)
    assert r.status_code in (302, 303)
    with Session(client.engine) as s:
        ev = s.exec(select(Event).where(Event.qr_code == "EVENT_03")).first()
        main = sv.get_event(s)
        assert (datetime.now() - ev.end_at).total_seconds() < 60
        assert main.qr_code == "SISO-DDP-SEOULLIGHT" and main.end_at.hour == 21
    client.post("/ops/scenario", data={"action": "restore_event"}, follow_redirects=False)
    with Session(client.engine) as s:
        assert s.exec(select(Event).where(Event.qr_code == "EVENT_03")).first().end_at.hour == 21


def test_existing_db_gets_demo_events(client):
    from app.seed import seed
    with Session(client.engine) as s:
        for e in sv.demo_events(s):
            s.delete(e)
        s.commit()
        seed(s)  # 이미 행사가 있는 DB: 시연 행사만 더한다
        assert [e.qr_code for e in sv.demo_events(s)] == list(NAMES)
        assert sv.get_event(s).qr_code == "SISO-DDP-SEOULLIGHT"
