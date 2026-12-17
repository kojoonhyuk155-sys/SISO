"""행사 상세 시트(포스터·공식 공지·문화포털)와 기후동행 단기권 표시."""
import html as H
import json
import re

from app.providers import seoul
from tests.test_flow import client  # noqa: F401


def _evs(page: str) -> list[dict]:
    return [json.loads(H.unescape(m)) for m in re.findall(r'data-ev="([^"]+)"', page)]


def test_event_row_keeps_only_web_links():
    r = seoul.event_row({"TITLE": "t", "STRTDATE": "2026-12-01 00:00:00.0", "END_DATE": "2026-12-31 00:00:00.0",
                         "MAIN_IMG": "https://culture.seoul.go.kr/x.jpg", "ORG_LINK": "javascript:alert(1)",
                         "HMPG_ADDR": "http://culture.seoul.go.kr/view.do?id=1"})
    assert r["poster"].startswith("https://") and r["org_link"] == "" and r["portal"].startswith("http://")


def test_events_page_rows_open_detail(client):  # noqa: F811
    page = client.get("/app/events").text
    assert 'id="evSheet"' in page and 'rel="noopener noreferrer"' in page and "공식 공지 보기" in page
    evs = _evs(page)
    assert evs, "행사 행이 있어야 한다"
    for e in evs:
        for k in ("poster", "org_link", "portal"):
            assert e[k] == "" or e[k].startswith(("http://", "https://"))
    light = [e for e in evs if "서울라이트" in e["title"]]
    if light:  # 내려받아 둔 DDP 자료가 있으면 포스터·공지 주소가 채워진다
        assert light[0]["poster"] and light[0]["org_link"]


def test_home_today_events_open_detail(client):  # noqa: F811
    page = client.get("/").text
    assert 'id="evSheet"' in page
    assert all(e["title"] for e in _evs(page))


def test_climate_short_pass_labels(client):  # noqa: F811
    page = client.get("/wallet").text
    assert "1·2·3·5·7일권, 여행객·단기 방문자용, 서울 지하철·버스" in page
    assert "따릉이는 포함되지 않아요" in page and "서울시 교통 누리집 기후동행카드 FAQ" in page
    btns = re.findall(r'value="(climate\d)"[^>]*>(.*?)</button>', page, re.S)
    assert dict(btns)["climate7"].count("가안") == 0 and all("가안" in t for k, t in btns if k != "climate7")
