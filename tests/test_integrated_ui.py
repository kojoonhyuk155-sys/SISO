"""통합 UI: 아래 탭(홈·이벤트·인증·월렛·마이), 휴대폰 전환 버튼 숨김, 마이 화면의 점주·운영 링크."""
import re
from pathlib import Path

from tests.test_flow import client  # noqa: F401


def _tabs(page: str) -> list[str]:
    nav = page.split('aria-label="이용자 메뉴"', 1)[1].split("</nav>", 1)[0]
    return re.findall(r"<span>([^<]+)</span>", nav)


def test_bottom_tabs_have_events(client):  # noqa: F811
    assert _tabs(client.get("/").text) == ["홈", "이벤트", "인증", "월렛", "마이"]
    ev = client.get("/app/events").text.split('aria-label="이용자 메뉴"', 1)[1].split("</nav>", 1)[0]
    assert re.search(r'href="/app/events" class="on"', ev)


def test_no_script_looks_for_removed_map_tab():
    # 지도 탭을 없앴으니 그 탭을 찾는 스크립트가 남으면 홈 지도 스크립트 전체가 멈춘다
    for p in Path("app/templates").rglob("*.html"):
        assert 'a[href="/#now"]' not in p.read_text(encoding="utf-8"), p


def test_map_still_redirects_home(client):  # noqa: F811
    r = client.get("/map", follow_redirects=False)
    assert r.status_code in (302, 303, 307) and r.headers["location"].startswith("/")


def test_role_switch_hidden_on_phone_and_linked_from_me(client):  # noqa: F811
    css = Path("app/static/css/v52.css").read_text(encoding="utf-8")
    assert re.search(r"@media \(max-width: 767\.98px\) \{\s*\.user-page \.role-nav \{ display: none; \}", css)
    me = client.get("/app/me").text
    assert 'href="/owner">사장님 화면' in me and 'href="/admin"' not in me


def test_laptop_phone_frame_view(client):  # noqa: F811
    page = client.get("/phone?u=/wallet").text
    assert '<iframe id="app" src="/wallet"' in page and 'allow="camera; geolocation' in page
    assert 'src="/"' in client.get("/phone?u=https://evil.example").text  # 밖 주소는 받지 않는다
    home = client.get("/").text
    assert "location.replace('/phone?u='" in home and "(owner|admin|ops|phone)" in home


def test_polish2_user_hints(client):  # noqa: F811
    home = client.get("/").text
    assert 'id="firstGuide"' in home and "처음이면 이렇게 써요" in home and "siso_guide" in home
    assert "애프터 미적용" not in home and "관람 인증하면 +2%p" in home
    store = client.get("/store/1").text
    assert "오늘 남은 시간 중 가장 높을 때" in store
    assert "그 자리에서 바로" in client.get("/receipt").text
    owner = client.get("/owner?store=1").text
    assert "새 손님 결제로 늘어난 이익 기준" in owner
    nav = client.get("/").text.split('aria-label="서비스 전환"', 1)[1].split("</nav>", 1)[0]
    assert "고객 앱" in nav and "사장님" in nav and "식당 점주" not in nav
    assert 'href="/ops"' not in nav  # 휴대폰·다른 기기에서는 '운영' 버튼이 없다
    wallet = client.get("/wallet").text
    assert "PoC" not in wallet and "본선 모의" not in wallet


def test_best_slot_window():
    from datetime import datetime
    from sqlmodel import Session, select
    from app.db import engine
    from app.models import Store
    from app import finance as fin
    with Session(engine) as s:
        st = s.exec(select(Store)).first()
        b = fin.best_slot(s, st, datetime.now().replace(hour=15, minute=7))
    assert b and b["start"] <= b["end"] and b["bp"] >= b["now_bp"]


def test_admin_merged(client):  # noqa: F811
    """운영자 대시보드는 없어지고, 지도는 사장님 화면, 나머지는 노트북 전용 운영 보조로 옮겼다."""
    from fastapi.testclient import TestClient
    from app.main import app
    owner = client.get("/owner?store=1").text
    assert "우리 동네 수요" in owner
    for leak in ("점포별 S와 페이백률", "규칙 관리", "부정 방지", "재원별 지급", "다른 점포 시소 사용 보전"):
        assert leak not in owner
    for path in ("/owner/layers/live.json",):
        st = client.get(path).json()["stores"][0]
        assert "s" not in st and "full" not in st
    r = client.get("/admin", follow_redirects=False)
    assert r.status_code == 307 and r.headers["location"] == "/owner"
    assert client.get("/ops").status_code == 403
    with TestClient(app, client=("127.0.0.1", 50000)) as local:
        r = local.get("/admin?msg=hi", follow_redirects=False)
        assert r.status_code == 307 and r.headers["location"].startswith("/ops?tab=perf")
        demo = local.get("/ops").text
        assert "SISO 운영" in demo and "시연 조작" in demo and "성과·정산" in demo and "규칙·부정 방지" in demo and "점포 점수" in demo
        nav = demo.split('aria-label="서비스 전환"', 1)[1].split("</nav>", 1)[0]
        assert 'href="/ops"' in nav and 'href="/admin"' not in nav
        assert "성과 지표" in local.get("/ops?tab=perf").text
        assert "규칙 관리" in local.get("/ops?tab=rules").text
        assert "점포별 S와 페이백률" in local.get("/ops?tab=stores").text
        r = local.post("/admin/budget", data={"budget": "300000"}, follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"].startswith("/ops?") and "tab=perf" in r.headers["location"]
