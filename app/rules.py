"""운영자 규칙 관리: 가안 수치를 화면에서 바꾸면 바로 반영한다.

값은 DB 설정('rules', JSON)에 두고, 요청마다 payback 모듈 값에 적용한다(바뀐 경우에만).
"""
from __future__ import annotations

import json
from datetime import timedelta

from sqlmodel import Session, select

from app import payback as pb
from app.db import get_setting, set_setting
from app.models import Event, Store

LINKED_KEY = "linked_events"
LINKED_DEFAULT_MAIN = "SISO-DDP-SEOULLIGHT"
LINKED_DEFAULT = LINKED_DEFAULT_MAIN  # 기본: DDP 서울라이트(서울윈터페스티벌 중구 야간 5% 페이백)만 행사 연계


def linked_codes(session: Session) -> set[str]:
    return {c for c in get_setting(session, LINKED_KEY, LINKED_DEFAULT).split(",") if c}


def is_linked(session: Session, event) -> bool:
    return bool(event) and event.qr_code in linked_codes(session)


# 키: (설명, 단위, 기본값, 최소, 최대)
FIELDS = {
    "base_indie_bp": ("기본률 · 개인 점포(가게 2% + 공공 2%)", "bp", 400, 0, 1000),
    "base_franchise_bp": ("기본률 · 프랜차이즈", "bp", 400, 0, 1000),
    "low_demand_max_bp": ("한산 가산 최대(× S)", "bp", 500, 0, 1000),
    "w_a": ("S 가중치 A(매출 여유)", "", 0.5, 0, 1),
    "w_b": ("S 가중치 B(혼잡도)", "", 0.3, 0, 1),
    "w_c": ("S 가중치 C(빈자리)", "", 0.2, 0, 1),
    "action_bp": ("크루 가산(4인 이상)", "bp", 50, 0, 200),
    "promo_max_bp": ("가게 선택 가산 최대", "bp", 100, 0, 300),
    "after_bp": ("관람 후 가산 · 평소", "bp", 200, 0, 500),
    "after_linked_bp": ("관람 후 가산 · 행사 연계", "bp", 500, 0, 1000),
    "after_hours": ("애프터 시간", "시간", 2, 0.5, 6),
    "event_radius_m": ("애프터·행사장 반경", "m", 1000, 200, 3000),
    "multi_bonus": ("애프터 2곳 결제 보너스", "시소", 1000, 0, 10000),
    "cap_normal_bp": ("상한 · 평소", "bp", 1000, 100, 2000),
    "cap_after_bp": ("상한 · 관람 후(평소)", "bp", 1200, 100, 2000),
    "cap_linked_bp": ("상한 · 관람 후(행사 연계)", "bp", 1500, 100, 2000),
    "month_user_cap": ("1인 월 적립 한도", "시소", 50000, 0, 10000000),
    "month_public_cap": ("1인 월 공공 지원 한도", "원", 25000, 0, 10000000),
    "daily_budget": ("하루 가산 예산", "시소", 300000, 0, 100000000),
    "store_month_cap": ("점포 월 가산 상한", "시소", 300000, 0, 100000000),
    "spot_siso": ("명소 방문 적립", "시소", 500, 0, 5000),
    "spot_daily_max": ("명소 적립 하루 최대", "곳", 2, 0, 10),
    "visit_siso": ("관람 적립(첫 관람 인증 1회)", "시소", 500, 0, 5000),
}
DEFAULTS = {k: v[2] for k, v in FIELDS.items()}
_applied: dict = {"raw": None}
RULES_KEY = "rules_v2"  # 페이백률 재계산 v2(12/19): 예전 저장값(rules)은 쓰지 않는다


def load(session: Session) -> dict:
    raw = get_setting(session, RULES_KEY, "")
    vals = dict(DEFAULTS)
    if raw:
        try:
            vals.update({k: v for k, v in json.loads(raw).items() if k in FIELDS})
        except ValueError:
            pass
    vals["daily_budget"] = int(get_setting(session, "daily_budget", str(vals["daily_budget"])))
    return vals


def apply(vals: dict) -> None:
    pb.BASE_BP["indie"], pb.BASE_BP["franchise"] = int(vals["base_indie_bp"]), int(vals["base_franchise_bp"])
    pb.LOW_DEMAND_MAX_BP = int(vals["low_demand_max_bp"])
    pb.W_A, pb.W_B, pb.W_C = float(vals["w_a"]), float(vals["w_b"]), float(vals["w_c"])
    pb.ACTION_BP, pb.AFTER_BP = int(vals["action_bp"]), int(vals["after_bp"])
    pb.AFTER_LINKED_BP, pb.PROMO_MAX_BP = int(vals["after_linked_bp"]), int(vals["promo_max_bp"])
    pb.CAP_LINKED_BP = int(vals["cap_linked_bp"])
    pb.MONTH_USER_CAP, pb.MONTH_PUBLIC_CAP = int(vals["month_user_cap"]), int(vals["month_public_cap"])
    pb.AFTER_WINDOW = pb.POST_EVENT_WINDOW = timedelta(hours=float(vals["after_hours"]))
    pb.EVENT_RADIUS_M, pb.MULTI_STORE_BONUS = int(vals["event_radius_m"]), int(vals["multi_bonus"])
    pb.CAP_NORMAL_BP, pb.CAP_AFTER_BP = int(vals["cap_normal_bp"]), int(vals["cap_after_bp"])
    pb.SPOT_SISO, pb.SPOT_DAILY_MAX = int(vals["spot_siso"]), int(vals["spot_daily_max"])
    pb.VISIT_SISO = int(vals["visit_siso"])


def sync(session: Session) -> None:
    """요청마다 부른다. DB 값이 바뀌었을 때만 다시 적용한다."""
    raw = get_setting(session, RULES_KEY, "")
    if raw != _applied["raw"]:
        apply(load(session))
        _applied["raw"] = raw
    pb.MAIN_AFTER_BP = pb.AFTER_LINKED_BP if LINKED_DEFAULT_MAIN in linked_codes(session) else pb.AFTER_BP


def save(session: Session, form: dict) -> list[str]:
    vals, errs = load(session), []
    for k, (label, _, default, lo, hi) in FIELDS.items():
        if k not in form or str(form[k]).strip() == "":
            continue
        try:
            v = float(str(form[k]).replace(",", ""))
        except ValueError:
            errs.append(f"{label}: 숫자가 아니에요")
            continue
        if not lo <= v <= hi:
            errs.append(f"{label}: {lo}~{hi} 사이로 넣어 주세요")
            continue
        vals[k] = v if isinstance(default, float) else int(v)
    if abs(vals["w_a"] + vals["w_b"] + vals["w_c"] - 1) > 0.001:
        errs.append("S 가중치 A+B+C는 1이어야 해요")
    if errs:
        return errs
    set_setting(session, RULES_KEY, json.dumps(vals, ensure_ascii=False))
    if "linked_set" in form:  # 행사 연계 켜고 끄기(체크된 행사 코드만)
        set_setting(session, LINKED_KEY, ",".join(str(v) for v in form.get("linked", [])))
    set_setting(session, "daily_budget", str(int(vals["daily_budget"])))
    for st in session.exec(select(Store)).all():
        st.monthly_bonus_cap = int(vals["store_month_cap"])
        session.add(st)
    for ev in session.exec(select(Event)).all():
        ev.radius_m = int(vals["event_radius_m"])
        session.add(ev)
    session.commit()
    sync(session)
    return []


def reset(session: Session) -> None:
    set_setting(session, RULES_KEY, json.dumps(DEFAULTS))
    set_setting(session, LINKED_KEY, LINKED_DEFAULT)
    set_setting(session, "daily_budget", str(DEFAULTS["daily_budget"]))
    save(session, {})
