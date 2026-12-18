"""SISO 페이백 산식.

기획안의 산식을 그대로 옮겼으며, 여기의 모든 비율과 상한은 가안(시범에서 검증·조정할 값)이다.
비율은 소수 오차를 피하려고 bp(1bp = 0.01%) 정수로 계산한다. 1시소 = 1원, 원 단위 버림.
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from datetime import timedelta

# ── 기본 페이백 ─────────────────────────────────────────
BASE_BP = {"indie": 200, "franchise": 150}  # 개인 2%, 프랜차이즈 1.5%

# ── 저수요 가산: 3%p × S, S = 0.5A + 0.3B + 0.2C ───────────
LOW_DEMAND_MAX_BP = 300
W_A, W_B, W_C = 0.5, 0.3, 0.2

CONGESTION_B = {"여유": 1.0, "보통": 0.67, "약간 붐빔": 0.33, "붐빔": 0.0}
CONGESTION_LEVELS = tuple(CONGESTION_B.keys())
OUTSIDE_LIVE_PLACE_B = 0.5  # 실시간 장소 반경 밖
POST_EVENT_B = 1.0  # 행사 종료 후 2시간, 행사장 반경 안

VACANCY_C = {"많음": 1.0, "보통": 0.5, "없음": 0.0}
VACANCY_LEVELS = tuple(VACANCY_C.keys())

# ── 행동 가산(점포가 켠 것만) ──────────────────────────────
ACTION_BP = 50  # 예약, 4인 이상 크루, 리뷰 각 0.5%p
ACTION_LABELS = {"reservation": "예약", "crew": "4인 이상 크루", "review": "리뷰"}
CREW_MIN = 4

# ── 애프터 이벤트 ─────────────────────────────────────────
AFTER_BP = 200  # 관람 QR 인증 후 2시간, 행사장 반경 1km 제휴점 +2%p
AFTER_WINDOW = timedelta(hours=2)
POST_EVENT_WINDOW = timedelta(hours=2)
MULTI_STORE_BONUS = 1000  # 같은 애프터 시간 안에 2곳 이상 결제 시

# ── 상한·수수료 ───────────────────────────────────────────
CAP_NORMAL_BP = 650  # 평소 6.5%
CAP_AFTER_BP = 850  # 애프터 적용 시 8.5%
FEE_BP = 150  # SISO 수수료 1.5% (대시보드 집계용)

# ── 점포 직접 가산·부담(기획안 4-4, 가안) ─────────────────────
PROMO_MAX_BP = 150  # 재원이 없을 때 점포가 한산 시간대에 거는 가산, 1.5%p까지
STORE_BURDEN_MAX_BP = 500  # 점포 부담(기본+행동+직접 가산) 상한 5%
VARIABLE_COST_RATE = 0.6  # 공헌이익 계산용 변동비율 60%
ROI_TARGET = 1.5

# ── 거리(가안) ────────────────────────────────────────────
EVENT_RADIUS_M = 1000  # 행사장 반경
LIVE_PLACE_RADIUS_M = 500  # 실시간 장소(DDP) 혼잡도를 적용하는 반경, 가안


def haversine_m(lat1: float, lng1: float, lat2: float, lng2: float) -> float:
    r = 6_371_000
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def _clamp01(x: float) -> float:
    return max(0.0, min(1.0, x))


def score_a(sales: float, all_sales: list[float]) -> tuple[float, float]:
    """A = 1 − (점포당 분기 야간 매출의 백분위). 반환: (A, 백분위)."""
    if len(all_sales) <= 1:
        return 0.5, 0.5
    below = sum(1 for v in all_sales if v < sales)
    pct = _clamp01(below / (len(all_sales) - 1))
    return round(1 - pct, 4), round(pct, 4)


def score_b(level: str | None, in_live_radius: bool, post_event_in_venue: bool) -> tuple[float, str]:
    """B = 실시간 장소 15분 혼잡도 점수."""
    if post_event_in_venue:
        return POST_EVENT_B, "행사 종료 후 2시간 이내, 행사장 반경 안이라 1로 고정"
    if not in_live_radius:
        return OUTSIDE_LIVE_PLACE_B, f"실시간 장소 반경({LIVE_PLACE_RADIUS_M}m) 밖이라 0.5"
    value = CONGESTION_B.get(level or "보통", CONGESTION_B["보통"])
    return value, f"실시간 혼잡도 '{level}' → {value}"


def score_c(reservations: int | None, seats: int, vacancy: str | None) -> tuple[float, str]:
    """C = 1 − 예약÷좌석. 예약 자료가 없으면 점주 입력 빈자리, 좌석 0이면 0."""
    if seats <= 0:
        return 0.0, "좌석 정보가 0이라 0"
    if reservations is not None:
        value = round(_clamp01(1 - reservations / seats), 4)
        return value, f"예약 {reservations}건 ÷ 좌석 {seats}석 → 1 − {reservations}/{seats} = {value}"
    value = VACANCY_C.get(vacancy or "보통", 0.5)
    return value, f"예약 자료 없음, 점주 입력 빈자리 '{vacancy}' → {value}"


def score_s(a: float, b: float, c: float) -> float:
    return round(_clamp01(W_A * a + W_B * b + W_C * c), 4)


@dataclass
class RateBreakdown:
    base_bp: int
    s: float
    low_demand_bp: int
    action_bp: int
    actions: list[str] = field(default_factory=list)
    after_bp: int = 0
    promo_bp: int = 0  # 점포 직접 가산(한산 시간대)
    raw_bp: int = 0
    cap_bp: int = CAP_NORMAL_BP
    total_bp: int = 0
    capped: bool = False

    def to_dict(self) -> dict:
        return asdict(self)

    @staticmethod
    def pct(bp: int) -> str:
        return f"{bp / 100:.2f}".rstrip("0").rstrip(".") + "%"


def compute_rate(
    *,
    is_franchise: bool,
    s: float,
    actions_used: set[str] | None = None,
    actions_enabled: set[str] | None = None,
    after: bool = False,
    base_bp: int | None = None,
    promo_bp: int = 0,
) -> RateBreakdown:
    """페이백률 = 기본 + 3%p×S + 행동 가산 + 애프터, 상한 적용."""
    base = base_bp if base_bp is not None else BASE_BP["franchise" if is_franchise else "indie"]
    low = round(LOW_DEMAND_MAX_BP * _clamp01(s))
    enabled = actions_enabled if actions_enabled is not None else set(ACTION_LABELS)
    used = sorted((actions_used or set()) & enabled & set(ACTION_LABELS))
    action = ACTION_BP * len(used)
    after_bp = AFTER_BP if after else 0
    promo = max(0, min(PROMO_MAX_BP, promo_bp))
    raw = base + low + action + after_bp + promo
    cap = CAP_AFTER_BP if after else CAP_NORMAL_BP
    total = min(raw, cap)
    return RateBreakdown(
        base_bp=base, s=s, low_demand_bp=low, action_bp=action, actions=used,
        after_bp=after_bp, promo_bp=promo, raw_bp=raw, cap_bp=cap, total_bp=total, capped=raw > cap,
    )


def siso_for(amount: int, bp: int) -> int:
    """결제액 × 비율, 원 단위 버림."""
    return amount * bp // 10_000


@dataclass
class Payout:
    siso: int
    base_siso: int
    bonus_siso: int
    base_only_reason: str | None = None


def payout(amount: int, rate: RateBreakdown, budget_left: int, store_cap_left: int) -> Payout:
    """가산분이 일 예산이나 점포 월 상한을 넘으면 가산 없이 기본만 지급."""
    base = siso_for(amount, rate.base_bp)
    full = siso_for(amount, rate.total_bp)
    bonus = full - base
    if bonus > budget_left:
        return Payout(base, base, 0, "오늘 가산 예산이 소진돼 기본 페이백만 지급")
    if bonus > store_cap_left:
        return Payout(base, base, 0, "점포 월 가산 상한에 도달해 기본 페이백만 지급")
    return Payout(full, base, bonus)


def fee_for(amount: int) -> int:
    return siso_for(amount, FEE_BP)


# ── 이용자 앱 확장(기획안 4-3·4-4, 모두 가안) ─────────────────────
SPOT_SISO = 500            # 야경명소 방문 적립(시소)
SPOT_DAILY_MAX = 2         # 하루 최대 적립 명소 수
VISIT_SISO = 500           # 관람 QR 인증 적립(이용자당 첫 관람 인증 1회, 시소), 가안 · 명소 적립과 같은 금액
SPOT_RADIUS_M = 300        # 명소 위치 인증 반경(가안)
SPOT_STORE_RADIUS_M = 1000 # 명소 적립 후 추천할 제휴점 반경
SISO_VALID_DAYS = 365      # 시소 유효기간 1년
EXPIRY_WARN_DAYS = 30      # 만료 예정 표시 기준
RESERVATION_MAX_PARTY = 12


# ── 고객 앱 상태 배지(가안): 기본률 위에 얼마나 더 붙었는지로 '기본·좋음·아주 좋음'을 나눈다 ─────
TIER_GOOD_BP = 100   # 기본률 + 1%p 이상이면 '좋음'
TIER_GREAT_BP = 200  # 기본률 + 2%p 이상이면 '아주 좋음'
EXAMPLE_AMOUNT = 40_000  # '4만 원 쓰면 약 ○○시소' 예시 금액


def rate_tier(total_bp: int, is_franchise: bool, after_bp: int = 0) -> dict:
    """지금 페이백률을 짧은 상태로. 애프터 가산은 등급에서 빼고 '애프터' 태그로 따로 보여 준다."""
    base = BASE_BP["franchise" if is_franchise else "indie"]
    extra = max(0, total_bp - base - after_bp)
    if extra >= TIER_GREAT_BP:
        label, cls = "아주 좋음", "great"
    elif extra >= TIER_GOOD_BP:
        label, cls = "좋음", "good"
    else:
        label, cls = "기본", "base"
    cap = CAP_AFTER_BP if after_bp else CAP_NORMAL_BP
    return dict(label=label, cls=cls, extra_bp=extra, base_bp=base, after=after_bp > 0,
                bar=min(100, round(total_bp / cap * 100)), cap_bp=cap,
                example=EXAMPLE_AMOUNT * total_bp // 10000)
