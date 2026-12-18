"""관람 인증 적립: 이용자당 첫 관람 인증 1회, 중복 방지, 완료 화면, DDP 코드도 같음, 운영 규칙에 금액 표시."""
import pytest
from sqlmodel import Session, select

from app import payback as pb
from app.models import Checkin, Ledger, User
from tests.test_pamphlet_qr import client  # noqa: F401  (같은 메모리 DB 픽스처, 127.0.0.1 접속)


def _checkin(client, qr):  # noqa: F811
    client.get("/customer")
    return client.post("/api/checkin", json={"qr": qr, "demo_location": True}).json()


def _ledger(client):  # noqa: F811
    with Session(client.engine) as s:
        user = s.exec(select(User)).first()
        return user.balance, s.exec(select(Ledger).where(Ledger.kind == "visit")).all()


@pytest.mark.parametrize("code", ["EVENT_01", "SISO-DDP-SEOULLIGHT"])
def test_first_checkin_rewards_once(client, code):  # noqa: F811
    d = _checkin(client, code)
    assert d["ok"] and d["reward"] == pb.VISIT_SISO == 500 and d["balance"] == 500
    assert "500시소 적립" in d["message"]
    bal, rows = _ledger(client)
    assert bal == 500 and len(rows) == 1 and rows[0].amount == 500 and "관람 적립" in rows[0].memo
    # 같은 행사를 다시 찍으면 인증은 되지만 적립은 '이미 받음'
    d2 = _checkin(client, code.lower() if code.startswith("EVENT") else code)
    assert d2["ok"] and d2["reward"] == 0 and d2["rewarded_before"] and "이미 받았어요" in d2["message"]
    bal, rows = _ledger(client)
    assert bal == 500 and len(rows) == 1


def test_only_first_checkin_rewards(client):  # noqa: F811
    d1 = _checkin(client, "EVENT_01")
    assert d1["reward"] == 500 and "첫 방문 500시소 적립" in d1["message"]
    d2 = _checkin(client, "EVENT_02")  # 다른 행사여도 두 번째는 적립 없음, 애프터는 그대로
    assert d2["ok"] and d2["reward"] == 0 and d2["rewarded_before"] and "첫 방문 적립은 이미 받았어요" in d2["message"]
    assert "+2%p" in d2["message"]
    for code in ("EVENT_03", "EVENT_02", "SISO-DDP-SEOULLIGHT"):
        assert _checkin(client, code)["reward"] == 0
    bal, rows = _ledger(client)
    assert bal == 500 and len(rows) == 1


def test_public_new_visitor_and_restart_get_first_reward(client, monkeypatch):  # noqa: F811
    monkeypatch.setenv("PUBLIC_DEMO", "1")
    assert _checkin(client, "EVENT_01")["reward"] == 500
    assert _checkin(client, "EVENT_02")["reward"] == 0
    client.post("/demo/restart")  # 내 체험 처음부터 → 다시 첫 인증
    assert client.post("/api/checkin", json={"qr": "EVENT_02"}).json()["reward"] == 500
    client.cookies.clear()  # 새 체험 계정
    assert _checkin(client, "EVENT_03")["reward"] == 500


def test_old_checkin_without_reward_gets_it_on_rescan(client):  # noqa: F811
    d = _checkin(client, "EVENT_02")
    with Session(client.engine) as s:  # 예전 버전에서 인증만 된 상태로 되돌린다(적립 없음)
        for c in s.exec(select(Checkin)).all():
            c.reward = 0; s.add(c)
        for l in s.exec(select(Ledger)).all():
            s.delete(l)
        u = s.exec(select(User)).first(); u.balance = 0; s.add(u)
        s.commit()
    assert d["ok"]
    d2 = _checkin(client, "EVENT_02")
    assert d2["reward"] == 500 and d2["balance"] == 500


def test_done_screen_shows_reward_balance_after_and_buttons(client):  # noqa: F811
    _checkin(client, "EVENT_03")
    page = client.get("/verify").text
    done = page.split('<div id="done">', 1)[1].split("<script", 1)[0]
    assert "첫 방문 +500시소 적립" in done and "지금 잔액" in done and "500시소" in done
    assert "페이백 +2%p" in done and "분 남음" in done
    assert 'href="/customer#now"' in done and 'href="/wallet"' in done
    _checkin(client, "EVENT_03")
    done = client.get("/verify").text.split('<div id="done">', 1)[1].split("<script", 1)[0]
    assert "첫 방문 적립은 이미 받았어요 · 애프터 +2%p는 적용돼요" in done


def test_wallet_counts_visit_reward(client):  # noqa: F811
    _checkin(client, "EVENT_01")
    page = client.get("/wallet").text
    assert "관람 적립" in page


def test_ops_rules_show_visit_amount(client):  # noqa: F811
    page = client.get("/ops?tab=rules").text
    assert "관람 적립(첫 관람 인증 1회)" in page and 'name="visit_siso"' in page
