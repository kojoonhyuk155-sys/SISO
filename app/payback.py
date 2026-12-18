"""SISO 페이백 산식.

페이백률 재계산 v2(12/19): 페이백률 = min(4 + 5×S + 가게 선택 + 크루 + 관람 후 가산, 상한).
기본 4% = 가게 2% + 공공 2%. 상한을 넘으면 공공 가산(한산 → 관람 후)부터 깎는다.
1인 월 적립 5만 시소, 그중 공공 지원분 2.5만 원까지(서울사랑상품권 1인 공공 지원과 같은 수준).
비율은 소수 오차를 피하려고 bp(1bp = 0.01%) 정수로 계산한다. 1시소 = 1원, 원 단위 버림.
"""
from __future__ import annotations

import math
from dataclasses import asdict, dataclass, field
from datetime import timedelta

# ── 기본 페이백 ─────────────────────────────────────────
BASE_BP = {"indie": 400, "franchise": 400}  # 기본 4% = 가게 2% + 공공 2% (시범은 골목 개인 점포, 프랜차이즈도 같은 계산)
STORE_BASE_BP = 200  # 기본 중 가게 부담
PUBLIC_BASE_BP = 200  # 기본 중 공공 부담

# ── 한산 가산(공공): 5%p × S, S = 0.5A + 0.3B + 0.2C ───────────
LOW_DEMAND_MAX_BP = 500
W_A, W_B, W_C = 0.5, 0.3, 0.2

CONGESTION_B = {"여유": 1.0, "보통": 0.67, "약간 붐빔": 0.33, "붐빔": 0.0}
CONGESTION_LEVELS = tuple(CONGESTION_B.keys())
OUTSIDE_LIVE_PLACE_B = 0.5  # 실시간 장소 반경 밖
POST_EVENT_B = 1.0  # 행사 종료 후 2시간, 행사장 반경 안

VACANCY_C = {"많음": 1.0, "보통": 0.5, "없음": 0.0}
VACANCY_LEVELS = tuple(VACANCY_C.keys())

# ── 행동 가산(점포가 켠 것만) ──────────────────────────────
ACTION_BP = 50  # 4인 이상 크루 +0.5%p(가게 부담). 예약·리뷰 가산은 v2에서 '가게 선택 가산'으로 대체
ACTION_LABELS = {"crew": "4인 이상 크루"}
CREW_MIN = 4

# ── 애프터 이벤트 ─────────────────────────────────────────
AFTER_BP = 200  # 관람 QR 인증 후 2시간, 행사장 반경 1km 제휴점 +2%p(평소, 공공)
AFTER_LINKED_BP = 500  # 행사 연계 행사(예: 서울윈터페스티벌)면 +2%p 대신 +5%p(행사 예산)
AFTER_WINDOW = timedelta(hours=2)
POST_EVENT_WINDOW = timedelta(hours=2)
MULTI_STORE_BONUS = 1000  # 같은 애프터 시간 안에 2곳 이상 결제 시

# ── 상한·수수료 ───────────────────────────────────────────
CAP_NORMAL_BP = 1000  # 평소 10%
CAP_AFTER_BP = 1200  # 관람 후(평소) 12%
CAP_LINKED_BP = 1500  # 관람 후(행사 연계) 15%
MAIN_AFTER_BP = AFTER_LINKED_BP  # 대표 행사(DDP)의 관람 후 가산: 행사 연계면 +5%p, 아니면 +2%p(rules.sync가 맞춘다)
MONTH_USER_CAP = 50_000  # 1인 월 적립 한도(시소)
MONTH_PUBLIC_CAP = 25_000  # 1인 월 공공 지원 한도(원)
FEE_BP = 150  # SISO 수수료 1.5% (대시보드 집계용)

# ── 점포 직접 가산·부담(기획안 4-4, 가안) ─────────────────────
PROMO_MAX_BP = 100  # 가게 선택 가산 0~1%p(가게가 켜고 끔, 가게 부담)
PROMO_STEPS = (0, 50, 100)
STORE_BURDEN_MAX_BP = 500  # 점포 부담(기본+행동+직접 가산) 상한 5%
VARIABLE_COST_RATE = 0.5  # 공헌이익 계산용 변동비율 60%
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
    return round(_clamp01(W_A * a + W_B * b + W_C * c), 2)  # 화면에 보이는 S(소수 둘째 자리)로 계산해 근거와 합계가 맞게


@dataclass
class RateBreakdown:
    base_bp: int
    s: float
    low_demand_bp: int
    action_bp: int
    actions: list[str] = field(default_factory=list)
    after_bp: int = 0
    promo_bp: int = 0  # 가게 선택 가산
    linked: bool = False  # 행사 연계 관람 후 가산
    raw_bp: int = 0
    cap_bp: int = CAP_NORMAL_BP
    total_bp: int = 0
    capped: bool = False

    @property
    def store_bp(self) -> int:
        """가게 부담: 기본 중 가게 2% + 가게 선택 + 크루."""
        return min(STORE_BASE_BP, self.base_bp) + self.promo_bp + self.action_bp

    @property
    def public_bp(self) -> int:
        """공공 부담: 기본 중 공공 2% + 한산 + 관람 후(상한으로 깎인 뒤)."""
        return self.total_bp - self.store_bp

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
    linked: bool = False,
) -> RateBreakdown:
    """페이백률 = min(기본 4 + 5%p×S + 가게 선택 + 크루 + 관람 후, 상한). 넘으면 한산 → 관람 후 순으로 깎는다."""
    base = base_bp if base_bp is not None else BASE_BP["franchise" if is_franchise else "indie"]
    low = round(LOW_DEMAND_MAX_BP * _clamp01(s))
    enabled = actions_enabled if actions_enabled is not None else set(ACTION_LABELS)
    used = sorted((actions_used or set()) & enabled & set(ACTION_LABELS))
    action = ACTION_BP * len(used)
    linked = bool(after and linked)
    after_bp = (AFTER_LINKED_BP if linked else AFTER_BP) if after else 0
    promo = max(0, min(PROMO_MAX_BP, promo_bp))
    raw = base + low + action + after_bp + promo
    cap = (CAP_LINKED_BP if linked else CAP_AFTER_BP) if after else CAP_NORMAL_BP
    total = min(raw, cap)
    over = raw - total
    cut = min(over, low)
    low, over = low - cut, over - cut
    after_bp -= min(over, after_bp)
    return RateBreakdown(
        base_bp=base, s=s, low_demand_bp=low, action_bp=action, actions=used,
        after_bp=after_bp, promo_bp=promo, linked=linked, raw_bp=raw, cap_bp=cap, total_bp=total, capped=raw > cap,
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
TIER_GOOD_BP = 150   # 기본률 + 1.5%p 이상이면 '좋음'
TIER_GREAT_BP = 300  # 기본률 + 3%p 이상이면 '아주 좋음'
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
    cap = (CAP_LINKED_BP if after_bp > AFTER_BP else CAP_AFTER_BP) if after_bp else CAP_NORMAL_BP
    return dict(label=label, cls=cls, extra_bp=extra, base_bp=base, after=after_bp > 0,
                bar=min(100, round(total_bp / cap * 100)), cap_bp=cap,
                example=EXAMPLE_AMOUNT * total_bp // 10000)
