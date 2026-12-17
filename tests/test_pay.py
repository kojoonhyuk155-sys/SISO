"""고객 앱 상태 배지 · 시소 페이 · 가게 쿠폰 · 사장님 카운터(모두 시연용 모의 결제)."""
from app import payback as pb
from tests.test_flow import client  # noqa: F401


def test_rate_tier_thresholds():
    assert pb.rate_tier(250, False)["label"] == "기본"        # 개인 2% + 0.5%p
    assert pb.rate_tier(300, False)["label"] == "좋음"        # +1%p
    assert pb.rate_tier(400, False)["label"] == "아주 좋음"   # +2%p
    assert pb.rate_tier(350, True)["label"] == "아주 좋음"    # 프랜차이즈 1.5% + 2%p
    t = pb.rate_tier(600, False, after_bp=200)               # 애프터는 등급에서 빼고 태그로
    assert t["label"] == "아주 좋음" and t["after"] and t["cap_bp"] == pb.CAP_AFTER_BP
    assert pb.rate_tier(400, False)["example"] == 1600       # 4만 원 × 4%


def test_rate_badges_on_screens(client):  # noqa: F811
    home = client.get("/").text
    assert 'class="tier tier-' in home and "상태 기준(가안)" in home and "TIER_SHORT" in home
    store = client.get("/store/1").text
    assert 'class="tier tier-' in store and "4만 원 쓰면 약" in store
    assert 'class="tier tier-' in client.get("/owner?store=1").text
