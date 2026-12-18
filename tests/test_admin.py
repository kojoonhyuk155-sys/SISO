from datetime import datetime

from sqlmodel import Session, select

from app.models import Event, Setting, User
from tests.test_flow import client  # noqa: F401  (픽스처 재사용)
from tests.test_ops_transit import local  # noqa: F401  (노트북에서 연 클라이언트)


def test_admin_moved_to_ops(local):  # noqa: F811
    """예전 운영자 화면은 운영 보조(/ops) 탭으로 옮겨졌다."""
    client = local
    client.post("/api/checkin", json={"qr": "SISO-DDP-SEOULLIGHT", "demo_location": True})
    client.get("/map")
    perf = client.get("/ops?tab=perf").text
    assert "단계별 전환" in perf and "관람 QR 인증" in perf and "성과 지표" in perf and "재원별 지급" in perf
    assert "정산 요약 (누적)" in perf and "본전 기준" in perf
    assert "점포별 S와 페이백률" in client.get("/ops?tab=stores").text

    client.post("/admin/congestion", data={"level": "붐빔"})
    with Session(client.engine) as s:
        assert s.get(Setting, "congestion_mock").value == "붐빔"

    client.post("/admin/end-event-now")
    with Session(client.engine) as s:
        ev = s.exec(select(Event).where(Event.demo == False)).one()
        assert abs((datetime.now() - ev.end_at).total_seconds()) < 5
    assert "애프터 진행 중" in client.get("/ops").text

    client.post("/admin/budget", data={"budget": "500,000"})
    with Session(client.engine) as s:
        assert s.get(Setting, "daily_budget").value == "500000"


def test_admin_rules_layers_fraud(local):  # noqa: F811
    from app import payback as pb
    from app import rules
    client = local
    assert client.get("/owner/layers/areas.geojson").status_code == 200
    live = client.get("/owner/layers/live.json").json()
    assert len(live["stores"]) == 15 and len(live["spots"]) == 51
    assert set(live["stores"][0]) == {"id", "name", "alley", "lat", "lng", "rate"}  # 다른 가게는 공개 정보만
    # 규칙 바꾸면 바로 반영, 잘못된 값은 거절, 되돌리기
    r = client.post("/admin/rules", data={"after_bp": "300", "w_a": "0.6", "w_b": "0.2", "w_c": "0.2"},
                    follow_redirects=False)
    assert "rule_err" not in r.headers["location"]
    client.get("/")
    assert pb.AFTER_BP == 300 and pb.W_A == 0.6
    bad = client.post("/admin/rules", data={"w_a": "0.9"}, follow_redirects=False)
    assert "rule_err" in bad.headers["location"]
    client.post("/admin/rules", data={"action": "reset"})
    client.get("/")
    assert pb.AFTER_BP == rules.DEFAULTS["after_bp"] and pb.W_A == 0.5
    # 부정 방지: 잘못된 QR, 승인번호 중복이 기록된다 (12/18 v9: 관람 인증 위치 확인은 없앰)
    client.post("/api/checkin", json={"qr": "NOT-A-SISO-QR"})
    from datetime import datetime as dt
    form = {"store_id": 1, "amount": "10000", "approval_no": "77770000",
            "paid_at": dt.now().strftime("%Y-%m-%dT%H:%M"), "crew_size": 1}
    client.post("/receipt/submit", data=form)
    client.post("/receipt/submit", data=form)
    page = client.get("/ops?tab=rules").text
    assert "승인번호 중복 1" in page and "잘못된 QR 1" in page and "1km 밖 인증" not in page and "규칙 관리" in page and "기획안 값으로 되돌리기" in page
