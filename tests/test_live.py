"""실시간 데이터 화면 연결: 키가 없어도 화면이 깨지지 않고, 주점 결제 후에는 따릉이를 안내하지 않는다."""
from datetime import datetime

from app.providers import seoul
from tests.test_flow import client  # noqa: F401


def _fake_bikes():
    return [dict(name="테스트 대여소", lat=37.5668, lng=127.0090, bikes=7, racks=10, dist_m=50)], datetime.now(), "실시간"


def _fake_trains():
    return [dict(line="2호선", direction="내선", heading="성수행 - 을지로4가방면", msg="2분 후", seconds=120,
                 received="")], datetime.now(), "실시간"


def test_pages_render_with_live_data(client, monkeypatch):  # noqa: F811
    monkeypatch.setattr(seoul.bikes, "get", _fake_bikes)
    monkeypatch.setattr(seoul.subway, "get", _fake_trains)
    page = client.get("/customer").text  # 12/18 v7: /map 은 지도 탭, 따릉이·열차는 홈 지도
    assert "테스트 대여소" in page and "2분 후" in page
    w = client.get("/wallet").text
    assert "귀가 안내" in w and "테스트 대여소" in w and "2분 후" in w
    assert "오늘 DDP 행사" in client.get("/").text


def test_no_bike_after_pub_payment(client, monkeypatch):  # noqa: F811
    monkeypatch.setattr(seoul.bikes, "get", _fake_bikes)
    monkeypatch.setattr(seoul.subway, "get", _fake_trains)
    form = {"store_id": 1, "amount": "30000", "approval_no": "77770000",  # 골목포차 1 = 주점
            "paid_at": datetime.now().strftime("%Y-%m-%dT%H:%M"), "crew_size": 1}
    client.post("/receipt/submit", data=form)
    w = client.get("/wallet").text
    assert "따릉이는 안내하지 않아요" in w and "테스트 대여소" not in w and "2분 후" in w


def test_post_event_same_minute_counts():
    from datetime import datetime
    from app.models import Event
    from app.services import in_post_event_window
    ev = Event(name="e", venue="v", lat=0, lng=0, qr_code="q", end_at=datetime(2026, 12, 18, 21, 0, 40))
    assert in_post_event_window(ev, datetime(2026, 12, 18, 21, 0))
    assert not in_post_event_window(ev, datetime(2026, 12, 18, 20, 59))
