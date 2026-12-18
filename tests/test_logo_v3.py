"""12/18 v3: 각 앱 안 머리 로고를 앱 아이콘처럼(고객 흰색·사장님 주황·카운터 남색)."""
from pathlib import Path

from tests.test_flow import client  # noqa: F401

ICONS = Path(__file__).resolve().parents[1] / "app" / "static" / "icons"
APP_UA = "Mozilla/5.0 (Linux; Android 16) AppleWebKit/537.36 Chrome/131.0 Mobile Safari/537.36 SISOApp/1.0.4 ({role})"


def test_icon_files_exist():
    for role in ("customer", "owner", "counter"):
        assert (ICONS / f"mark-{role}.png").is_file() and (ICONS / f"app-{role}.png").is_file()


def test_header_logo_follows_page_on_web(client):  # noqa: F811
    assert 'src="/static/icons/mark-customer.png' in client.get("/customer").text
    assert 'src="/static/icons/mark-owner.png' in client.get("/owner").text
    counter = client.get("/counter?store=1").text
    assert 'src="/static/icons/mark-counter.png' in counter and "app-counter.png" in counter  # 파비콘도 카운터 색


def test_header_logo_follows_app_role(client):  # noqa: F811
    # 사장님 앱에서 카운터 화면을 열어도 사장님 앱 로고, 고객 앱은 고객 로고
    t = client.get("/counter?store=1", headers={"user-agent": APP_UA.format(role="owner")}).text
    assert 'src="/static/icons/mark-owner.png' in t
    assert 'src="/static/icons/mark-customer.png' in client.get("/wallet", headers={"user-agent": APP_UA.format(role="customer")}).text


def test_install_cards_show_app_icons(client):  # noqa: F811
    t = client.get("/install").text
    for role in ("customer", "owner", "counter"):
        assert f'src="/static/icons/app-{role}.png' in t
