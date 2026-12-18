from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import uuid
from collections import deque
from contextlib import asynccontextmanager
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Optional
from urllib.parse import quote

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, File, Form, HTTPException, Query, Request, UploadFile
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from markupsafe import Markup
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, select

from app import payback as pb
from app import areas
from app import finance as fin
from app import rules
from app import services as sv
from app import userapp as ua
from app import ops
from app import taxi
from app import bike
from app import transit as tr
from app import sample
from app import pay as sp
from app import install as inst
from app import public
from app import version as appver
from app import growth as gr
from app import stay as stay_mod
from app.barcode import code128_svg
from app.providers import citydata
from app.providers.places import places as live_places
from app.db import UPLOAD_DIR, engine, get_session, init_db, set_setting
from app.models import (BikeRide, Checkin, Event, HotdealVoucher, Ledger, OpsLog, Receipt, Review, StepLog, Store, TaxiRide,
                        StayBooking, User)
from app.providers import seoul
from app.providers.ocr import get_ocr
from app.seed import default_event_end, reset, seed

BASE = Path(__file__).resolve().parent
load_dotenv(BASE.parent / ".env")
COOKIE = "siso_uid"


@asynccontextmanager
async def lifespan(_app: FastAPI):
    init_db()
    with Session(engine) as s:
        try:
            seed(s)
        except IntegrityError:  # 서버 두 개(8000·8443)가 같은 DB를 동시에 처음 만들 때: 먼저 넣은 쪽을 쓴다
            s.rollback()
        if public.on():
            try:
                public.seed_sample(s)
            except IntegrityError:
                s.rollback()
    if public.on() and not os.getenv("SISO_NO_WARMER"):
        public.start_warmer()
    yield


def _sync_rules(session: Session = Depends(get_session)) -> None:
    rules.sync(session)  # 운영자가 바꾼 규칙(가안 수치)을 요청마다 반영


app = FastAPI(title="SISO", lifespan=lifespan, dependencies=[Depends(_sync_rules)])
app.add_middleware(GZipMiddleware, minimum_size=1000)
app.mount("/static", StaticFiles(directory=BASE / "static"), name="static")
app.mount("/uploads", StaticFiles(directory=UPLOAD_DIR), name="uploads")
templates = Jinja2Templates(directory=BASE / "templates")


# ── 템플릿 도우미 ─────────────────────────────────────────
def _won(n) -> str:
    return f"{int(n):,}"


def _pct(bp) -> str:
    return pb.RateBreakdown.pct(int(bp))


def _hm(dt: Optional[datetime]) -> str:
    return dt.strftime("%H:%M") if dt else "-"


def _mdhm(dt: Optional[datetime]) -> str:
    return dt.strftime("%m.%d %H:%M:%S") if dt else "-"


def _remain(td) -> str:
    if not td:
        return ""
    m = int(td.total_seconds() // 60)
    return f"{m // 60}시간 {m % 60}분" if m >= 60 else f"{m}분"


templates.env.filters.update(won=_won, pct=_pct, hm=_hm, mdhm=_mdhm, remain=_remain)
templates.env.globals.update(STATUS={"pending": "점주 승인 대기", "approved": "승인", "rejected": "거절",
                                     "refunded": "환불·회수"},
                             ACTION_LABELS=pb.ACTION_LABELS, STEP_LABELS=sv.STEP_LABELS)


def tmap_attr() -> Markup:
    """지도 페이지 <html>에 붙일 TMAP 스크립트 주소. 키가 없으면 빈 문자열(Leaflet만 씀)."""
    key = os.getenv("TMAP_APP_KEY", "").strip()
    if not key:
        return Markup("")
    v2 = f"https://apis.openapi.sk.com/tmap/jsv2?version=1&appKey={quote(key)}"
    if os.getenv("TMAP_VECTOR", "1").strip().lower() in ("0", "false", "no", "off"):
        return Markup(' data-tmap-src="{}"').format(v2)
    v3 = f"https://apis.openapi.sk.com/tmap/vectorjs?version=1&appKey={quote(key)}"  # 벡터 지도(먼저 시도)
    return Markup(' data-tmap3-src="{}" data-tmap-src="{}"').format(v3, v2)


templates.env.globals["tmap_attr"] = tmap_attr
templates.env.globals["rate_tier"] = pb.rate_tier
templates.env.globals["pb"] = pb  # 12/19 첫 방문 소개 카드의 페이백 숫자(규칙과 같게)
templates.env.globals["td"] = timedelta  # 12/18 v9: 숙박 날짜 계산


def sample_count(request: Request) -> int:
    """예시 데이터가 들어 있으면 그 인원 수(화면에 '예시 데이터' 표시용). 테스트의 DB 바꿔치기도 따른다."""
    dep = request.app.dependency_overrides.get(get_session, get_session)
    gen = dep()
    try:
        return sample.count(next(gen))
    finally:
        gen.close()


templates.env.globals["sample_count"] = sample_count
templates.env.globals["public_demo"] = public.on
templates.env.globals["screen_version"] = appver.SCREEN
templates.env.globals["static_v"] = appver.STATIC_V
templates.env.globals["app_update"] = appver.app_update


def logo_role(request) -> str:
    """머리 로고·파비콘 색: 앱 안이면 그 앱(고객·사장님·카운터), 웹이면 화면 주소로 고른다(새 로고 아이콘과 같은 색)."""
    got = appver.app_in(request.headers.get("user-agent", ""))
    if got:
        return got[1]
    path = request.url.path
    if path.startswith(("/counter", "/owner/counter")):
        return "counter"
    if path.startswith(("/owner", "/admin")):
        return "owner"
    return "customer"


templates.env.globals["logo_role"] = logo_role
templates.env.globals["ops_operator"] = public.is_operator
templates.env.globals["http_url"] = lambda request, path: _http_url(request, path)
templates.env.globals["why_numbers"] = public.why_numbers


# ── 휴대폰 홈 화면에 앱처럼 추가(PWA) ─────────────────────────
MANIFEST = {
    "name": "SISO 시소 · 서울 밤 골목 페이백", "short_name": "SISO", "lang": "ko",
    "description": "행사 끝나고 골목으로. 지금 페이백률이 높은 가게를 보고 시소를 모아 교통에 써요.",
    "start_url": "/?src=home", "scope": "/", "display": "standalone", "orientation": "portrait",
    "background_color": "#F5F7FB", "theme_color": "#1E2A4A",
    "icons": [
        {"src": "/static/icons/icon-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any"},
        {"src": "/static/icons/icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any"},
        {"src": "/static/icons/maskable-512.png", "sizes": "512x512", "type": "image/png", "purpose": "maskable"},
    ],
}
# 서비스 워커: 오프라인 캐시는 하지 않는다(시연 중 옛 화면이 남지 않게). 네트워크 그대로 통과만 한다.
SW_JS = """self.addEventListener('install', () => self.skipWaiting());
self.addEventListener('activate', (e) => e.waitUntil(self.clients.claim()));
self.addEventListener('fetch', () => {});
"""


@app.get("/manifest.webmanifest", include_in_schema=False)
def manifest():
    return JSONResponse(MANIFEST, media_type="application/manifest+json")


@app.get("/sw.js", include_in_schema=False)
def service_worker():
    return Response(SW_JS, media_type="text/javascript", headers={"Service-Worker-Allowed": "/", "Cache-Control": "no-cache"})


APP_SEEN: deque = deque(maxlen=50)


@app.middleware("http")
async def device_login(request: Request, call_next):
    """기기마다 쿠키 토큰을 주고, 처음 보는 토큰이면 새 이용자('방문자 N')를 만든다."""
    token = request.cookies.get(COOKIE, "")
    if not (16 <= len(token) <= 64 and token.isalnum()):
        token = secrets.token_hex(16)
    request.state.siso_token = token
    ua = request.headers.get("user-agent", "")
    if "SISOApp/" in ua and request.method == "GET":  # 앱 버전 띠 확인용: 앱이 보낸 버전을 남긴다(최근 50건)
        APP_SEEN.append(dict(at=datetime.now().strftime("%H:%M:%S"), path=request.url.path[:60],
                             app=" ".join(appver.app_in(ua) or ("?", "?")), ua=ua[-60:]))
    response = await call_next(request)
    if response.headers.get("content-type", "").startswith("text/html"):
        response.headers.setdefault("Cache-Control", "no-cache")  # 앱(WebView)이 옛 화면을 다시 보여 주지 않게
    token = getattr(request.state, "siso_token", token)  # /join 이 다른 계정으로 바꿨을 수 있다
    if request.cookies.get(COOKIE) != token:
        response.set_cookie(COOKIE, token, max_age=60 * 60 * 24 * 30, samesite="lax")
    return response


def current_user(request: Request, session: Session = Depends(get_session)) -> User:
    return sv.user_for_token(session, request.state.siso_token)


ADMIN_COOKIE = "siso_admin"


def _admin_pin() -> str:
    return os.getenv("ADMIN_PIN", "").strip()


def _pin_digest(pin: str) -> str:
    return hashlib.sha256(f"siso:{pin}".encode()).hexdigest()


def require_staff(request: Request) -> None:
    """.env에 ADMIN_PIN이 있으면 점주·운영 화면에 PIN을 요구한다(없으면 열림)."""
    pin = _admin_pin()
    if pin and request.cookies.get(ADMIN_COOKIE) != _pin_digest(pin):
        raise HTTPException(303, headers={"Location": f"/pin?next={request.url.path}"})


@app.get("/pin", response_class=HTMLResponse)
def pin_form(request: Request, next: str = "/owner", err: str = ""):
    return render(request, "pin.html", next=next if next.startswith("/") else "/owner", err=err)


@app.post("/pin")
def pin_submit(pin: str = Form(...), next: str = Form("/owner")):
    target = next if next.startswith("/") and not next.startswith("//") else "/owner"
    if not _admin_pin() or pin.strip() != _admin_pin():
        return RedirectResponse(f"/pin?next={target}&err=1", status_code=303)
    resp = RedirectResponse(target, status_code=303)
    resp.set_cookie(ADMIN_COOKIE, _pin_digest(_admin_pin()), max_age=60 * 60 * 12, samesite="lax")
    return resp


def render(request: Request, name: str, **ctx):
    return templates.TemplateResponse(request, name, ctx)


def _all_sales(session: Session) -> list[int]:
    return [s.quarterly_night_sales for s in session.exec(select(Store)).all()]


def _live(cache) -> dict:
    data, at, source = cache.get()
    return dict(data=data, at=at, source=source)


def home_guide(session: Session, user: User) -> dict:
    """귀가 안내: 마지막 결제 점포(없으면 DDP) 기준 가까운 따릉이와 지하철 다음 열차.
    오늘 주점 결제가 있으면 따릉이는 빼고 대중교통·택시만 안내한다(기획안 4-3)."""
    today = datetime.now().date()
    mine = session.exec(select(Receipt).where(Receipt.user_id == user.id, Receipt.status != "rejected")
                        .order_by(Receipt.created_at.desc())).all()
    stores = {s.id: s for s in session.exec(select(Store)).all()}
    last = stores.get(mine[0].store_id) if mine else None
    drank = any(r.paid_at.date() == today and stores.get(r.store_id) and stores[r.store_id].category == "주점"
                for r in mine)
    lat, lng = (last.lat, last.lng) if last else seoul.DDP
    bike = _live(seoul.bikes)
    sub = _live(seoul.subway)
    return dict(origin=last.name if last else "DDP", drank=drank,
                bikes=[] if drank else seoul.nearest_bikes(lat, lng, 3), bike_at=bike["at"], bike_src=bike["source"],
                trains=seoul.next_trains(1), sub_at=sub["at"], sub_src=sub["source"], station=seoul.SUBWAY_STATION)

@app.get("/healthz", include_in_schema=False)
def healthz(session: Session = Depends(get_session)):
    session.execute(text("SELECT 1"))
    return {"ok": True}


# ── 공개 시연 안내(PUBLIC_DEMO=1일 때 첫 화면) ─────────────────
@app.get("/", response_class=HTMLResponse, include_in_schema=False)
def root(request: Request, session: Session = Depends(get_session), user: User = Depends(current_user)):
    if not public.on():
        return home(request, session, user)
    if request.query_params.get("src") == "home":  # 홈 화면에 추가한 앱으로 열면 바로 고객 앱
        return RedirectResponse("/customer", status_code=303)
    # 공개 주소 첫 화면: 로고 + 들어가기 버튼만. 고객 앱은 휴대폰(노트북 서버·앱)에서 보는 화면 그대로
    return templates.TemplateResponse(request, "public_start.html", {})


@app.get("/guide", response_class=HTMLResponse, include_in_schema=False)
def demo_guide(request: Request, session: Session = Depends(get_session), user: User = Depends(current_user)):
    """예전 공개 첫 화면(체험 안내). 첫 화면에서는 뺐고 주소로만 남겨 둔다."""
    mobile = public.is_mobile(request.headers.get("user-agent", ""))
    return render(request, "demo_home.html", mobile=mobile, user=user, sample=public.SAMPLE_CODE,
                  demo_events=[dict(code=e.qr_code, name=e.name) for e in sv.demo_events(session)],
                  demo_note=sp.DEMO_NOTE, try_store=session.get(Store, public.TRY_STORE_ID), visit=pb.VISIT_SISO)


@app.post("/demo/restart")
def demo_restart(session: Session = Depends(get_session), user: User = Depends(current_user)):
    """내 체험 처음부터: 이 방문자(쿠키)의 기록만 지운다."""
    public.restart_visitor(session, user)
    return RedirectResponse("/customer?restarted=1", status_code=303)


@app.post("/demo/counter-try")
def demo_counter_try(code: str = Form(...), amount: str = Form(str(public.TRY_AMOUNT)),
                     session: Session = Depends(get_session), user: User = Depends(current_user)):
    """혼자서 결제 끝까지: 시연 가게 카운터에 금액을 직접 입력한 주문을 만들고, 내 시소 페이 코드를 채워 연다."""
    code = "".join(ch for ch in code if ch.isdigit())
    pc = session.exec(select(sp.PayCode).where(sp.PayCode.code == code, sp.PayCode.user_id == user.id)).first()
    if not pc:
        raise HTTPException(404, "내 결제 코드가 아니에요.")
    amt = int("".join(ch for ch in amount if ch.isdigit()) or 0) or public.TRY_AMOUNT
    amt = min(amt, public.MAX_AMOUNT)
    if not sp.default_card(session, user.id) and sp.available(session, user) > 0:
        amt = min(amt, sp.available(session, user))  # 카드(모의)가 없으면 가진 시소 안에서 결제해 보게
    st = _store_or_404(session, public.TRY_STORE_ID)
    try:
        o = sp.create_direct(session, st, amt)
    except sv.SisoError as e:
        return RedirectResponse(_counter_url(st.id, "pay", err=str(e)), status_code=303)
    return RedirectResponse(f"/counter?store={st.id}&tab=pay&order={o.id}&code={code}", status_code=303)


# ── 1. 홈 = 페이백률 지도 (한 화면) ───────────────────────
@app.get("/customer", response_class=HTMLResponse)
def home(request: Request, session: Session = Depends(get_session), user: User = Depends(current_user)):
    now = datetime.now()
    checkin = sv.active_checkin(session, user.id, now)
    event = sv.event_of(session, checkin)  # 관람 인증한 행사(없으면 DDP)
    # 제휴점이 반경 안에 없는 시연 행사(한강·경복궁)는 지도를 제휴점이 있는 DDP 쪽에 둔다
    map_event = event if not (event.demo and sv.venue_stores(session, event)[1]) else sv.get_event(session)
    level, source = sv.congestion(session)
    recent = session.exec(select(Ledger).where(Ledger.user_id == user.id).order_by(Ledger.at.desc()).limit(3)).all()
    ev = _live(seoul.events)
    ev_list = seoul.with_details((ev["data"] or {}).get("events", []) if ev["data"] else [])
    today = now.strftime("%Y-%m-%d")
    ddp_today = [e for e in ev_list if e["start"] <= today <= e["end"]]
    ddp_next = [e for e in ev_list if e["start"] > today][:3]
    rows = _store_rows(session, user, now)
    sv.log_step(session, user.id, "map_view")
    bike, sub = _live(seoul.bikes), _live(seoul.subway)
    return render(request, "home.html", user=user, event=event, map_event=map_event, now=now, checkin=checkin,
                  top3=ua.top_alleys(rows), progress=ua.after_progress(session, user, now),
                  ddp_today=ddp_today, ddp_next=ddp_next, ev_at=ev["at"], ev_src=ev["source"],
                  after_left=sv.after_remaining(checkin, now), event_ended=now >= event.end_at,
                  level=level, source=source, recent=recent,
                  rows=sorted(rows, key=lambda r: -r["rate_bp"]), rows_json=json.dumps(rows, ensure_ascii=False),
                  categories=sorted({r["category"] for r in rows}),
                  bikes_json=json.dumps(bike["data"] or [], ensure_ascii=False),
                  trains_json=json.dumps(seoul.next_trains(2), ensure_ascii=False),
                  station=dict(name=seoul.SUBWAY_STATION, lat=seoul.SUBWAY_POS[0], lng=seoul.SUBWAY_POS[1]),
                  bike_at=bike["at"], bike_src=bike["source"], sub_at=sub["at"], sub_src=sub["source"],
                  banners=gr.banners(session, now), banner_href=gr.banner_href,
                  deals=sorted(gr.hotdeals(session, user, now), key=lambda d: (d["left"] == 0, d["siso"]))[:6],
                  mall=gr.mall_items(session, user, now))


# ── 2. 관람 QR 인증 ──────────────────────────────────────
@app.get("/verify", response_class=HTMLResponse)
def verify(request: Request, session: Session = Depends(get_session), user: User = Depends(current_user)):
    checkin = sv.active_checkin(session, user.id, datetime.now())
    event = sv.event_of(session, checkin)
    done = _checkin_result(session, event, checkin.qr_code, checkin, user) if checkin else None
    return render(request, "verify.html", user=user, event=event, checkin=checkin, done=done,
                  demo_events=[dict(code=e.qr_code, name=e.name) for e in sv.demo_events(session)])


def _checkin_result(session: Session, event, code: str, checkin: Checkin | None = None,
                    user: User | None = None) -> dict:
    """인증 완료 화면에 보일 것: 행사 이름·행사 ID·장소·시연 표시·관람 적립·잔액·애프터 안내·추천 제휴점."""
    ids, nearest = sv.venue_stores(session, event)
    stores = sorted(((s, pb.haversine_m(s.lat, s.lng, event.lat, event.lng)) for s in session.exec(select(Store)).all()
                     if s.id in ids), key=lambda x: x[1])
    info = sv.demo_info(event.qr_code) if event.demo else {}
    out = dict(event=event.name, code=code, venue=event.venue, demo=event.demo, tagline=info.get("tagline", ""),
               end=event.end_at.strftime("%H:%M"), nearest=nearest,
               stores=[dict(id=s.id, name=s.name, alley=s.alley, dist_m=round(d)) for s, d in stores[:5]])
    if checkin and user:
        until = checkin.at + pb.AFTER_WINDOW
        out.update(reward=checkin.reward, rewarded_before=checkin.reward == 0 and _visit_rewarded(session, user.id),
                   balance=user.balance, after_bp=_after_bp(session, event), after_until=until.strftime("%H:%M"),
                   after_left_min=max(0, int((until - datetime.now()).total_seconds() // 60)))
    return out


def _after_bp(session: Session, event) -> int:
    """관람 후 가산: 행사 연계 행사면 +5%p, 아니면 +2%p."""
    return pb.AFTER_LINKED_BP if rules.is_linked(session, event) else pb.AFTER_BP


def _visit_rewarded(session: Session, user_id: int) -> bool:
    """첫 관람 인증 적립을 이미 받았나(어느 행사든 이용자 1회)."""
    return session.exec(select(Checkin.id).where(Checkin.user_id == user_id, Checkin.reward > 0)).first() is not None


@app.post("/api/checkin")
async def api_checkin(request: Request, session: Session = Depends(get_session),
                      user: User = Depends(current_user)):
    body = await request.json()
    qr = str(body.get("qr", "")).strip()
    event = sv.checkin_event(session, qr)
    if not event:
        sv.log_step(session, user.id, "fraud", f"잘못된 관람 QR: {qr[:30]}")
        return JSONResponse({"ok": False, "message": "행사 관람 QR이 아니에요. 다시 스캔해 주세요."}, 400)
    # 12/18 v9: 관람 인증은 행사장에 붙은 QR만으로 해요(위치 확인 없음). 기록 좌표는 행사장 좌표.
    demo, lat, lng, how = True, event.lat, event.lng, "QR 인증"
    c = Checkin(user_id=user.id, event_id=event.id, qr_code=event.qr_code, lat=lat, lng=lng, demo_location=demo)
    # 관람 적립: 이용자당 첫 관람 인증 1회만(가안). 두 번째부터는 다른 행사여도 적립 없이 관람 후 가산만.
    if pb.VISIT_SISO > 0 and not _visit_rewarded(session, user.id):
        c.reward = pb.VISIT_SISO
        user.balance += c.reward
        session.add_all([user, Ledger(user_id=user.id, kind="visit", amount=c.reward, at=c.at,
                                      memo=f"관람 적립 · {event.name}")])
    session.add(c)
    session.commit()
    session.refresh(c)
    session.refresh(user)
    sv.log_step(session, user.id, "checkin", f"{event.name}({event.qr_code}) · {how}"
                + (f" · 관람 적립 {c.reward}" if c.reward else ""))
    got = f"첫 방문 {c.reward:,}시소 적립! " if c.reward else "첫 방문 적립은 이미 받았어요. "
    return {"ok": True, **_checkin_result(session, event, event.qr_code, c, user),
            "message": f"{event.name} 관람 인증 완료. {got}지금부터 2시간 동안 근처 제휴점 결제 페이백 +{pb.RateBreakdown.pct(_after_bp(session, event))}p예요."}


# ── 3. 페이백률 지도 ─────────────────────────────────────
def _store_rows(session: Session, user: User, now: datetime) -> list[dict]:
    level, _ = sv.congestion(session)
    sales = _all_sales(session)
    rows = []
    for s in session.exec(select(Store).order_by(Store.id)).all():
        rate, scores, checkin = sv.rate_for_store(session, s, user.id, now, set(), level, sales)
        best, _, _ = sv.rate_for_store(session, s, user.id, now, sv.enabled_actions(s), level, sales)
        rows.append(dict(id=s.id, name=s.name, alley=s.alley, category=s.category, lat=s.lat, lng=s.lng,
                         rate_bp=rate.total_bp, best_bp=best.total_bp, s=scores["s"], a=scores["a"],
                         b=scores["b"], c=scores["c"],
                         franchise=s.is_franchise, dist_m=scores["dist_m"], slot=fin.best_slot(session, s, now),
                         example_siso=pb.siso_for(40_000, rate.total_bp),
                         base_bp=rate.base_bp, low_bp=rate.low_demand_bp, after_bp=rate.after_bp, promo_bp=rate.promo_bp,
                         full=scores["full"]))
    return rows


@app.get("/phone", response_class=HTMLResponse)
def phone_view(request: Request, u: str = "/"):
    """노트북에서 고객용 앱을 휴대폰 크기 화면으로 보여 준다(앱 화면은 iframe 안에서 휴대폰 너비로 그려짐)."""
    if not u.startswith("/") or u.startswith("//") or u.startswith("/phone"):
        u = "/"
    ctx = {"u": u}
    if public.on():  # 공개 모드 PC 왼쪽: 휴대폰으로 같은 화면 열기 QR(공개 주소)
        ctx["phone_url"] = public.PUBLIC_URL + "/customer"
        ctx["phone_qr"] = Markup(ops.qr_svg(ctx["phone_url"]))
    return templates.TemplateResponse(request, "phone.html", ctx)


@app.get("/map")
def map_page():
    """예전 주소(인쇄물·대본): 아래 탭 '지도'(12/18 v7)."""
    return RedirectResponse("/app/map", status_code=307)


@app.get("/app/map", response_class=HTMLResponse)
def app_map(request: Request, region: str = "", session: Session = Depends(get_session),
            user: User = Depends(current_user)):
    """페이백 지도 탭: 지도 + 끌어올리는 '지역별 페이백' 시트(지역을 고르면 그 지역 가게만)."""
    now = datetime.now()
    checkin = sv.active_checkin(session, user.id, now)
    event = sv.event_of(session, checkin)
    map_event = event if not (event.demo and sv.venue_stores(session, event)[1]) else sv.get_event(session)
    rows = sorted(_store_rows(session, user, now), key=lambda r: -r["rate_bp"])
    regs = gr.regions(rows)
    sv.log_step(session, user.id, "map_view", "지도 탭")
    level, source = sv.congestion(session)
    return render(request, "map.html", user=user, rows=rows, regions=regs, region=region if region in
                  {r["name"] for r in regs} else "", rows_json=json.dumps(rows, ensure_ascii=False),
                  regions_json=json.dumps(regs, ensure_ascii=False), map_event=map_event, level=level, source=source,
                  after_left=sv.after_remaining(checkin, now), deal_stores={d["store_id"] for d in gr.HOTDEALS},
                  spots_json=json.dumps([dict(id=s["id"], name=s["name"], lat=s["lat"], lng=s["lng"], kind=s.get("kind", ""),
                                              free=s.get("free", "")) for s in ua.spots()], ensure_ascii=False),
                  done_spots=[v.spot_id for v in ua.spot_visits_today(session, user.id, now)])


# ── 시소 핫딜(12/18 v7): 모은 시소로 가게 음료·안주·사이드 ─────────────
@app.get("/app/hotdeal", response_class=HTMLResponse)
def app_hotdeal(request: Request, kind: str = "", msg: str = "", err: str = "",
                session: Session = Depends(get_session), user: User = Depends(current_user)):
    now = datetime.now()
    deals = gr.hotdeals(session, user, now)
    if kind in gr.HOTDEAL_KINDS:
        deals = [d for d in deals if d["kind"] == kind]
    return render(request, "hotdeal.html", user=user, deals=deals, kind=kind, kinds=gr.HOTDEAL_KINDS,
                  avail=sp.available(session, user), rule=gr.HOTDEAL_RULE, msg=msg, err=err, bands=gr.HOTDEAL_BANDS,
                  ends=next(iter(gr.hotdeals(session, user, now)), {}).get("ends"))


@app.post("/app/hotdeal/{key}/buy")
def app_hotdeal_buy(key: str, session: Session = Depends(get_session), user: User = Depends(current_user)):
    try:
        v = gr.buy_hotdeal(session, user, key)
    except sv.SisoError as e:
        return RedirectResponse(f"/app/hotdeal?err={quote(str(e))}", status_code=303)
    return RedirectResponse(f"/wallet/hotdeal/{v.id}?new=1", status_code=303)


# ── 시소몰 특가(12/18 v8): 입점 온라인 쇼핑몰 특가 상품을 시소로 ─────────────
@app.get("/app/mall", response_class=HTMLResponse)
def app_mall(request: Request, cat: str = "", msg: str = "", err: str = "",
             session: Session = Depends(get_session), user: User = Depends(current_user)):
    items = gr.mall_items(session, user)
    if cat in gr.MALL_CATS:
        items = [m for m in items if m["cat"] == cat]
    sv.log_step(session, user.id, "mall_view")
    return render(request, "mall.html", user=user, items=items, cat=cat, cats=gr.MALL_CATS,
                  avail=sp.available(session, user), rule=gr.MALL_RULE, tiers=gr.MALL_TIERS, msg=msg, err=err)


@app.post("/app/mall/{key}/buy")
def app_mall_buy(key: str, session: Session = Depends(get_session), user: User = Depends(current_user)):
    try:
        o = gr.buy_mall(session, user, key)
    except sv.SisoError as e:
        return RedirectResponse(f"/app/mall?err={quote(str(e))}", status_code=303)
    paid = f"시소 {o.siso:,}" + (f" + {o.card_label} {o.card:,}원" if o.card else "")
    return RedirectResponse(f"/app/mall?msg={quote(f'주문 완료! {o.title} {o.price:,}원 · {paid}. 배송은 {o.seller}에서 해요.')}#{key}",
                            status_code=303)


# ── 시소 쓰기·모으기(12/18 v9): 쓰는 곳을 기준별로 묶은 한 화면 ─────────────
@app.get("/app/use", response_class=HTMLResponse)
def app_use(request: Request, session: Session = Depends(get_session), user: User = Depends(current_user)):
    return render(request, "use.html", user=user, groups=gr.USE_GROUPS, avail=sp.available(session, user),
                  card=sp.default_card(session, user.id), card_label=sp.card_label,
                  share=gr.PARTNER_SISO_BP, bands=gr.HOTDEAL_BANDS)


@app.get("/app/earn", response_class=HTMLResponse)
def app_earn(request: Request, session: Session = Depends(get_session), user: User = Depends(current_user)):
    now = datetime.now()
    checkin = sv.active_checkin(session, user.id, now)
    return render(request, "earn.html", user=user, items=gr.EARN_ITEMS, avail=sp.available(session, user),
                  summary=ua.wallet_summary(session, user, now), checkin=checkin,
                  after_left=sv.after_remaining(checkin, now), event=sv.event_of(session, checkin))


# ── 시소로 숙박 예약(12/18 v9) ─────────────────────────────
def _stay_day(v: str) -> date:
    try:
        return date.fromisoformat(v) if v else datetime.now().date()
    except ValueError:
        return datetime.now().date()


@app.get("/app/stay", response_class=HTMLResponse)
def app_stay(request: Request, day: str = "", msg: str = "", err: str = "",
             session: Session = Depends(get_session), user: User = Depends(current_user)):
    d = _stay_day(day)
    sv.log_step(session, user.id, "stay_view")
    return render(request, "stay.html", user=user, stays=stay_mod.stays(session, d), day=d,
                  today=datetime.now().date(), avail=sp.available(session, user), rule=stay_mod.STAY_RULE,
                  msg=msg, err=err)


@app.get("/app/stay/{key}", response_class=HTMLResponse)
def app_stay_detail(key: str, request: Request, day: str = "", nights: int = 1, guests: int = 2, use: str = "max",
                    err: str = "", session: Session = Depends(get_session), user: User = Depends(current_user)):
    s = stay_mod.stay(key)
    if not s:
        raise HTTPException(404, "숙소를 찾을 수 없어요.")
    d = _stay_day(day)
    nights = max(1, min(stay_mod.MAX_NIGHTS, nights))
    guests = max(1, min(s["max_guests"], guests))
    q, qerr = None, ""
    try:
        want = None if use == "max" else 0 if use == "none" else gr.siso_cap(s["price"] * nights) // 2 // 10 * 10
        q = stay_mod.quote(session, user, key, d, nights, guests, want)
    except sv.SisoError as e:
        qerr = str(e)
    return render(request, "stay_detail.html", user=user, s=s, day=d, nights=nights, guests=guests, use=use, q=q,
                  qerr=qerr, err=err, today=datetime.now().date(), max_nights=stay_mod.MAX_NIGHTS,
                  avail=sp.available(session, user), rule=stay_mod.STAY_RULE, timedelta=timedelta,
                  left=stay_mod.booked_rooms(session, key, d))


@app.post("/app/stay/{key}/book")
def app_stay_book(key: str, day: str = Form(...), nights: int = Form(1), guests: int = Form(2), use: str = Form("max"),
                  session: Session = Depends(get_session), user: User = Depends(current_user)):
    s = stay_mod.stay(key)
    if not s:
        raise HTTPException(404, "숙소를 찾을 수 없어요.")
    d = _stay_day(day)
    try:
        want = None if use == "max" else 0 if use == "none" else gr.siso_cap(s["price"] * nights) // 2 // 10 * 10
        b = stay_mod.book(session, user, key, d, nights, guests, want)
    except sv.SisoError as e:
        return RedirectResponse(f"/app/stay/{key}?day={d}&nights={nights}&guests={guests}&use={use}&err={quote(str(e))}",
                                status_code=303)
    return RedirectResponse(f"/wallet/stay/{b.id}?new=1", status_code=303)


@app.get("/wallet/stay/{bid}", response_class=HTMLResponse)
def wallet_stay(bid: int, request: Request, new: int = 0, msg: str = "", err: str = "",
                session: Session = Depends(get_session), user: User = Depends(current_user)):
    b = session.get(StayBooking, bid)
    if not b or b.user_id != user.id:
        raise HTTPException(404, "예약을 찾을 수 없어요.")
    return render(request, "stay_booking.html", user=user, b=b, s=stay_mod.stay(b.stay_key) or {}, new=new, msg=msg,
                  err=err, timedelta=timedelta, today=datetime.now().date())


@app.post("/wallet/stay/{bid}/cancel")
def wallet_stay_cancel(bid: int, session: Session = Depends(get_session), user: User = Depends(current_user)):
    b = session.get(StayBooking, bid)
    if not b or b.user_id != user.id:
        raise HTTPException(404, "예약을 찾을 수 없어요.")
    try:
        stay_mod.cancel(session, user, b)
    except sv.SisoError as e:
        return RedirectResponse(f"/wallet/stay/{bid}?err={quote(str(e))}", status_code=303)
    return RedirectResponse(f"/wallet/stay/{bid}?msg={quote('예약을 취소했어요. 쓴 시소는 돌려받았어요.')}", status_code=303)


# ── 시연 준비물(12/18 v9): 다른 화면(노트북)에 띄워 놓고 휴대폰으로 찍는 QR·영수증 ───────────
@app.get("/kit", response_class=HTMLResponse, include_in_schema=False)
def demo_kit(request: Request, session: Session = Depends(get_session)):
    main_ev = sv.get_event(session)
    demo = sv.demo_events(session)
    spot = ua.spot(32) or {}
    # 12/19: 팜플렛(책자)에 실린 행사 QR 전부 + 대표 행사
    qrs = []
    for e in demo:
        info = sv.demo_info(e.qr_code)
        qrs.append(dict(code=e.qr_code, name=e.name, en=info.get("en", ""), venue=e.venue, tagline=info.get("tagline", ""),
                        program=info.get("program", []), svg=ops.qr_svg(e.qr_code)))
    qrs.append(dict(code=main_ev.qr_code, name=main_ev.name, en="SEOUL LIGHT DDP", venue=main_ev.venue,
                    tagline="DDP 외벽을 캔버스로 한 미디어아트", program=[], svg=ops.qr_svg(main_ev.qr_code)))
    store = session.get(Store, 3)
    rc = "receipt-store3-public.png" if store and store.name != "시장전집 3" else "receipt-store3.png"
    return templates.TemplateResponse(request, "kit.html", {
        "qrs": qrs, "spot": dict(id=32, name=spot.get("name", "낙산공원"), code=ua.spot_qr(32), svg=ops.qr_svg(ua.spot_qr(32))),
        "store_name": store.name if store else "", "receipt_img": rc})


@app.get("/api/event")
def api_event(qr: str = "", session: Session = Depends(get_session), user: User = Depends(current_user)):
    """관람 QR 스캔 직후: 어떤 행사인지 보여 주는 배너용 정보(12/18 v9)."""
    ev = sv.checkin_event(session, qr)
    if not ev:
        return JSONResponse({"ok": False, "message": "행사 관람 QR이 아니에요. 다시 스캔해 주세요."}, 400)
    info = sv.demo_info(ev.qr_code) if ev.demo else {}
    now = datetime.now()
    ended = now >= ev.end_at
    return {"ok": True, "code": ev.qr_code, "name": ev.name, "venue": ev.venue, "demo": ev.demo,
            "tagline": info.get("tagline", ""), "program": [f"{t} {n}" for t, n in info.get("program", [])],
            "end": ev.end_at.strftime("%H:%M"), "ended": ended, "radius_m": ev.radius_m,
            "reward": 0 if _visit_rewarded(session, user.id) else pb.VISIT_SISO, "after_bp": _after_bp(session, ev),
            "after_hours": int(pb.AFTER_WINDOW.total_seconds() // 3600)}


def _my_voucher(session: Session, user: User, vid: int) -> HotdealVoucher:
    v = session.get(HotdealVoucher, vid)
    if not v or v.user_id != user.id:
        raise HTTPException(404, "핫딜 쿠폰을 찾을 수 없어요.")
    return v


@app.get("/wallet/hotdeal/{vid}", response_class=HTMLResponse)
def wallet_hotdeal(vid: int, request: Request, new: int = 0, msg: str = "", err: str = "",
                   session: Session = Depends(get_session), user: User = Depends(current_user)):
    gr.vouchers(session, user.id)  # 기간 지난 것 정리
    v = _my_voucher(session, user, vid)
    return render(request, "hotdeal_voucher.html", user=user, v=v, store=session.get(Store, v.store_id), new=new,
                  msg=msg, err=err, rule=gr.HOTDEAL_RULE)


@app.post("/wallet/hotdeal/{vid}/use")
def wallet_hotdeal_use(vid: int, session: Session = Depends(get_session), user: User = Depends(current_user)):
    """가게 직원이 손님 휴대폰에서 '직원 확인'을 누른다(카운터·사장님 화면에서도 번호로 처리 가능)."""
    v = _my_voucher(session, user, vid)
    try:
        gr.use_voucher(session, v)
    except sv.SisoError as e:
        return RedirectResponse(f"/wallet/hotdeal/{vid}?err={quote(str(e))}", status_code=303)
    return RedirectResponse(f"/wallet/hotdeal/{vid}?msg={quote('사용 완료! 맛있게 드세요.')}", status_code=303)


# ── 홈 배너(12/18 v7): 서울시 협찬 행사 · 가게 광고 · 핫딜 ─────────────
@app.get("/go/banner/{key}")
def go_banner(key: str, session: Session = Depends(get_session), user: User = Depends(current_user)):
    b = gr.banner(key)
    if not b:
        return RedirectResponse("/customer", status_code=303)
    gr.log_banner(session, user.id, key)
    return RedirectResponse(gr.banner_target(b), status_code=303)


@app.get("/app/promo/{key}", response_class=HTMLResponse)
def app_promo(key: str, request: Request, session: Session = Depends(get_session), user: User = Depends(current_user)):
    b = gr.banner(key)
    if not b or b["kind"] != "seoul":
        raise HTTPException(404, "행사를 찾을 수 없어요.")
    now = datetime.now()
    stores = ua.stores_near(session, b["lat"], b["lng"], 1500, user.id, now, n=4)
    return render(request, "promo.html", user=user, b=dict(b, label=gr.BANNER_LABEL[b["kind"]], photo=gr.BANNER_PHOTOS.get(key, ("", ""))[0],
                                                       credit=gr.BANNER_PHOTOS.get(key, ("", ""))[1]), stores=stores,
                  festival=gr.FESTIVAL, live=b["start"] <= now.date() <= b["end"])


# ── 4. 점포 상세 ─────────────────────────────────────────
@app.get("/store/{store_id}", response_class=HTMLResponse)
def store_page(store_id: int, request: Request, session: Session = Depends(get_session),
               user: User = Depends(current_user)):
    store = session.get(Store, store_id)
    if not store:
        raise HTTPException(404, "점포를 찾을 수 없어요.")
    now = datetime.now()
    enabled = sv.enabled_actions(store)
    rate, scores, checkin = sv.rate_for_store(session, store, user.id, now, enabled)
    level, source = sv.congestion(session)
    sv.log_step(session, user.id, "store_view", store.name)
    reviews = session.exec(select(Review).where(Review.store_id == store.id).order_by(Review.created_at.desc())
                           .limit(10)).all()
    names = {u.id: u.name for u in session.exec(select(User)).all()}
    return render(request, "store.html", user=user, store=store, rate=rate, scores=scores, enabled=enabled,
                  event=sv.get_event(session), slot=fin.best_slot(session, store, now),
                  reviews=reviews, names=names, msg=request.query_params.get("msg", ""),
                  err=request.query_params.get("err", ""),
                  my_resv=ua.my_reservation_today(session, user.id, store.id, now),
                  default_visit=(now + timedelta(minutes=30)).strftime("%Y-%m-%dT%H:%M"),
                  checkin=checkin, level=level, source=source, example=pb.siso_for(40_000, rate.total_bp),
                  min_bp=rate.total_bp - rate.action_bp, pb=pb, now_hm=now.strftime("%H:%M"))


# ── 5. 영수증 인증 ───────────────────────────────────────
@app.get("/receipt", response_class=HTMLResponse)
def receipt_form(request: Request, store: Optional[int] = None, session: Session = Depends(get_session),
                 user: User = Depends(current_user)):
    stores = session.exec(select(Store).order_by(Store.id)).all()
    mine = session.exec(select(Receipt).where(Receipt.user_id == user.id)
                        .order_by(Receipt.created_at.desc()).limit(5)).all()
    names = {s.id: s.name for s in stores}
    return render(request, "receipt.html", user=user, stores=stores, selected=store, mine=mine, names=names)


@app.post("/receipt/ocr", response_class=HTMLResponse)
async def receipt_ocr(request: Request, store_id: int = Form(...), photo: Optional[UploadFile] = File(None),
                      used_reservation: bool = Form(False), crew_size: int = Form(1),
                      wrote_review: bool = Form(False), review_photo: Optional[UploadFile] = File(None),
                      session: Session = Depends(get_session), user: User = Depends(current_user)):
    store = session.get(Store, store_id)
    if not store:
        raise HTTPException(404, "점포를 찾을 수 없어요.")
    photo_name = None
    if photo is not None and photo.filename:
        ext = Path(photo.filename).suffix.lower()[:5] or ".jpg"
        photo_name = f"{uuid.uuid4().hex}{ext}"
        (UPLOAD_DIR / photo_name).write_bytes(await photo.read())
    review_name = _save_upload(review_photo.filename, await review_photo.read()) if review_photo is not None and review_photo.filename else None
    if review_name:
        wrote_review = True
    result = get_ocr().extract(str(UPLOAD_DIR / photo_name) if photo_name else None)
    resv = ua.my_reservation_today(session, user.id, store.id, datetime.now())
    if resv:  # 앱으로 예약한 점포면 예약 방문·인원을 미리 채운다
        used_reservation = True
        crew_size = max(crew_size, resv.party_size)
    return render(request, "receipt_confirm.html", user=user, store=store, result=result, photo=photo_name,
                  used_reservation=used_reservation, crew_size=crew_size, wrote_review=wrote_review,
                  review_photo=review_name, enabled=sv.enabled_actions(store), error=None)


def _save_upload(filename: str, data: bytes) -> Optional[str]:
    """올린 사진을 uploads 에 저장하고 파일 이름을 돌려준다(비었으면 None)."""
    if not data:
        return None
    name = f"{uuid.uuid4().hex}{Path(filename).suffix.lower()[:5] or '.jpg'}"
    (UPLOAD_DIR / name).write_bytes(data)
    return name


@app.post("/receipt/submit")
def receipt_submit(request: Request, store_id: int = Form(...), amount: str = Form(...),
                   approval_no: str = Form(...), paid_at: str = Form(...), photo: str = Form(""),
                   used_reservation: bool = Form(False), crew_size: int = Form(1),
                   wrote_review: bool = Form(False), review_photo: str = Form(""), pay_method: str = Form("card"),
                   review_file: Optional[UploadFile] = File(None), session: Session = Depends(get_session),
                   user: User = Depends(current_user)):
    store = session.get(Store, store_id)
    if not store:
        raise HTTPException(404, "점포를 찾을 수 없어요.")
    if review_file is not None and review_file.filename:
        review_photo = _save_upload(review_file.filename, review_file.file.read()) or review_photo
    review_photo = Path(review_photo).name if review_photo else ""  # 경로 조작 막기
    if review_photo:
        wrote_review = True
    try:
        amt = int("".join(ch for ch in amount if ch.isdigit()) or 0)
        paid = datetime.fromisoformat(paid_at)
        if public.on():  # 공개 시연 남용 방지(가안)
            if amt > public.MAX_AMOUNT:
                raise sv.SisoError(f"1건 {public.MAX_AMOUNT:,}원까지 올릴 수 있어요.")
            if public.receipts_today(session, user.id, datetime.now()) >= public.MAX_RECEIPTS_PER_DAY:
                raise sv.SisoError(f"하루 {public.MAX_RECEIPTS_PER_DAY}건까지 올릴 수 있어요. 내일 다시 올려 주세요.")
        r = sv.submit_receipt(session, user_id=user.id, store=store, amount=amt, approval_no=approval_no,
                              paid_at=paid, photo_path=photo or None, used_reservation=used_reservation,
                              crew_size=crew_size, wrote_review=wrote_review, pay_method=pay_method)
    except (sv.SisoError, ValueError) as e:
        if isinstance(e, sv.DuplicateApprovalError):
            sv.log_step(session, user.id, "fraud", f"승인번호 중복 거절: {approval_no} ({store.name})")
        from app.providers.ocr import OcrResult
        msg = str(e) if isinstance(e, sv.SisoError) else "결제 시각 형식을 확인해 주세요."
        try:
            paid_dt = datetime.fromisoformat(paid_at)
        except ValueError:
            paid_dt = datetime.now()
        result = OcrResult(amount=int("".join(ch for ch in amount if ch.isdigit()) or 0),
                           approval_no=approval_no, paid_at=paid_dt, note="")
        return render(request, "receipt_confirm.html", user=user, store=store, result=result, photo=photo,
                      used_reservation=used_reservation, crew_size=crew_size, wrote_review=wrote_review,
                      review_photo=review_photo, enabled=sv.enabled_actions(store), error=msg)
    if review_photo:
        r.review_photo = review_photo
        session.add(r)
        session.commit()
    resv = ua.my_reservation_today(session, user.id, store.id, paid)
    if resv and used_reservation:
        resv.status = "visited"
        session.add(resv)
        session.commit()
    return RedirectResponse(f"/receipt/{r.id}", status_code=303)


# ── 6. 적립 결과 ─────────────────────────────────────────
@app.get("/receipt/{receipt_id}", response_class=HTMLResponse)
def receipt_result(receipt_id: int, request: Request, session: Session = Depends(get_session),
                   user: User = Depends(current_user)):
    r = session.get(Receipt, receipt_id)
    if not r:
        raise HTTPException(404, "영수증을 찾을 수 없어요.")
    store = session.get(Store, r.store_id)
    return render(request, "receipt_result.html", guide=home_guide(session, user), user=user, r=r, store=store, rate=sv.breakdown_of(r),
                  scores=json.loads(r.scores_json))


@app.get("/api/receipt/{receipt_id}")
def receipt_status(receipt_id: int, session: Session = Depends(get_session)):
    r = session.get(Receipt, receipt_id)
    if not r:
        raise HTTPException(404)
    return {"status": r.status}


# ── 7. 시소 월렛 ─────────────────────────────────────────
@app.get("/wallet", response_class=HTMLResponse)
def wallet(request: Request, msg: str = "", err: str = "", session: Session = Depends(get_session),
           user: User = Depends(current_user)):
    ledger = session.exec(select(Ledger).where(Ledger.user_id == user.id).order_by(Ledger.at.desc())).all()
    stores = session.exec(select(Store).order_by(Store.id)).all()
    earned = sum(l.amount for l in ledger if l.kind in ua.EARN_KINDS)
    used = -sum(l.amount for l in ledger if l.kind == "use")
    clawed = -sum(l.amount for l in ledger if l.kind == "clawback")
    now = datetime.now()
    guide = home_guide(session, user)
    bike = _live(seoul.bikes)
    return render(request, "wallet.html", guide=guide, user=user, month_cap=sv.month_usage(session, user.id, datetime.now()), ledger=ledger, stores=stores, earned=earned, used=used,
                  summary=ua.wallet_summary(session, user, now), pb=pb, clawed=clawed, msg=msg, err=err,
                  card=tr.card_of(session, user.id), fares=tr.FARES, card_types=tr.CARD_TYPES, bike_site=tr.BIKE_SITE, fare_ok=tr.CONFIRMED,
                  drank=tr.drank_today(session, user.id, now), code=request.query_params.get("code", ""),
                  near_bikes=seoul.nearest_bikes(*seoul.DDP, 3), bike_src=bike["source"], bike_at=bike["at"],
                  transit_used=-sum(l.amount for l in ledger if l.memo.startswith(tr.MEMO_PREFIX)),
                  coupons=sp.coupons(session, user.id), avail=sp.available(session, user), held=sp.held(session, user.id),
                  store_names={s.id: s.name for s in stores}, coupon_amounts=sp.COUPON_AMOUNTS, demo_note=sp.DEMO_NOTE,
                  pay_cards=sp.cards(session, user.id), companies=sp.CARD_COMPANIES,
                  vouchers=gr.vouchers(session, user.id, now), mall_orders=gr.mall_orders(session, user.id),
                  stays=stay_mod.bookings(session, user.id), today=now.date(),
                  hotdeal_used=-sum(l.amount for l in ledger if l.kind == "hotdeal"))


@app.post("/wallet/card")
def wallet_card_any(kind: str = Form(...), company: str = Form(...), nickname: str = Form(""), last4: str = Form(...),
                    session: Session = Depends(get_session), user: User = Depends(current_user)):
    """월렛 '내 카드': 결제 카드 등록(12/18 v9: 교통카드 등록은 뺐다)."""
    try:
        if kind == "transit":
            c = tr.register_card(session, user, company, nickname, last4)
            done = f"교통카드 {c.card_type} ****{c.last4}를 등록했어요."
        elif kind == "pay":
            c = sp.add_card(session, user, company, nickname, last4)
            done = f"결제 카드 {sp.card_label(c)}를 등록했어요."
        else:
            raise sv.SisoError("카드 종류를 골라 주세요.")
    except sv.SisoError as e:
        return RedirectResponse(f"/wallet?err={quote(str(e))}#cards", status_code=303)
    return RedirectResponse(f"/wallet?msg={quote(done)}#cards", status_code=303)


@app.post("/wallet/transit/card")
def wallet_card(card_type: str = Form(...), nickname: str = Form(""), last4: str = Form(...),
                session: Session = Depends(get_session), user: User = Depends(current_user)):
    try:
        c = tr.register_card(session, user, card_type, nickname, last4)
    except sv.SisoError as e:
        return RedirectResponse(f"/wallet?err={quote(str(e))}#transit", status_code=303)
    return RedirectResponse(f"/wallet?msg={quote(f'{c.card_type} ****{c.last4}를 등록했어요.')}#transit", status_code=303)


@app.post("/wallet/transit/auto")
def wallet_auto(on: str = Form(""), back: str = Form(""), session: Session = Depends(get_session),
                user: User = Depends(current_user)):
    frag = "#cards" if back == "cards" else "#transit"
    try:
        c = tr.set_auto_pay(session, user, on == "1")
    except sv.SisoError as e:
        return RedirectResponse(f"/wallet?err={quote(str(e))}{frag}", status_code=303)
    return RedirectResponse(f"/wallet?msg={quote('자동 차감을 껐어요.')}{frag}", status_code=303)


@app.post("/wallet/transit/pay")
def wallet_transit_pay(item: str = Form(...), session: Session = Depends(get_session), user: User = Depends(current_user)):
    try:
        entry, code = tr.pay(session, user, item)
    except sv.SisoError as e:
        return RedirectResponse(f"/wallet?err={quote(str(e))}#transit", status_code=303)
    name = tr.FARES[item][0]
    done = f"{name} 결제 완료. 이용권 번호로 대여·충전해요." if code else f"{name} 결제 완료."
    return RedirectResponse(f"/wallet?msg={quote(done)}&code={code}#transit", status_code=303)


# ── SISO 제휴 택시 호출(모의) ─────────────────────────────
def _taxi_origin(session: Session, user: User, key: str, lat: float | None, lng: float | None, store_id: int | None):
    store = session.get(Store, store_id) if store_id else None
    last = session.exec(select(Checkin).where(Checkin.user_id == user.id).order_by(Checkin.at.desc())).first()
    event = sv.event_of(session, last) if last else sv.get_event(session)
    opts = taxi.origins(session, user, event, store)
    if key == "here" and lat is not None and lng is not None:
        return dict(key="here", name="현재 위치", lat=lat, lng=lng), opts
    for o in opts:
        if o["key"] == key:
            return o, opts
    return opts[0], opts


@app.get("/taxi", response_class=HTMLResponse)
def taxi_page(request: Request, frm: str = Query("", alias="from"), store: int | None = None, err: str = "",
              session: Session = Depends(get_session), user: User = Depends(current_user)):
    origin, opts = _taxi_origin(session, user, frm, None, None, store)
    rides = session.exec(select(TaxiRide).where(TaxiRide.user_id == user.id).order_by(TaxiRide.id.desc())).all()[:3]
    return render(request, "taxi.html", user=user, origin=origin, origins=opts, dests=taxi.dests(), regions=taxi.REGIONS,
                  store_id=store, err=err, rides=rides, note=taxi.MOCK_NOTE, labels=taxi.STEP_LABELS,
                  avail=sp.available(session, user), card=sp.default_card(session, user.id), seoul_poly=taxi.SEOUL)


@app.get("/taxi/quote")
def taxi_quote(o_lat: float, o_lng: float, d_lat: float, d_lng: float, region: str = "서울"):
    try:
        return taxi.quote((o_lat, o_lng), (d_lat, d_lng), region)
    except sv.SisoError as e:
        return JSONResponse({"ok": False, "message": str(e)}, 400)


@app.post("/taxi/call")
def taxi_call(origin: str = Form(...), dest: str = Form(...), region: str = Form("서울"), store_id: str = Form(""),
              here_lat: str = Form(""), here_lng: str = Form(""),
              session: Session = Depends(get_session), user: User = Depends(current_user)):
    sid = int(store_id) if store_id.isdigit() else None
    try:
        hl, hg = (float(here_lat), float(here_lng)) if origin == "here" and here_lat and here_lng else (None, None)
    except ValueError:
        hl = hg = None
    o, _ = _taxi_origin(session, user, origin, hl, hg, sid)
    d = next((x for x in taxi.dests() if x["key"] == dest), None)
    try:
        if not d:
            raise sv.SisoError("도착지를 골라 주세요.")
        ride = taxi.call(session, user, o, d, region, limit=taxi.MAX_CALLS_PER_DAY if public.on() else None)
    except sv.SisoError as e:
        back = f"/taxi?err={quote(str(e))}" + (f"&store={sid}" if sid else "")
        return RedirectResponse(back, status_code=303)
    return RedirectResponse(f"/taxi/ride/{ride.id}", status_code=303)


@app.get("/taxi/ride/{ride_id}", response_class=HTMLResponse)
def taxi_ride(ride_id: int, request: Request, err: str = "", session: Session = Depends(get_session),
              user: User = Depends(current_user)):
    try:
        ride = taxi.get(session, user, ride_id)
    except sv.SisoError as e:
        raise HTTPException(404, str(e))
    return render(request, "taxi_ride.html", user=user, ride=ride, split=taxi.split(session, user, ride), err=err,
                  note=taxi.MOCK_NOTE, labels=taxi.STEP_LABELS, steps=taxi.STEPS, demo_note=sp.DEMO_NOTE,
                  companies=sp.CARD_COMPANIES)


@app.post("/taxi/ride/{ride_id}/card")
def taxi_card(ride_id: int, company: str = Form(...), last4: str = Form(...), session: Session = Depends(get_session),
              user: User = Depends(current_user)):
    try:
        taxi.get(session, user, ride_id)
        sp.add_card(session, user, company, "택시 결제", last4)
    except sv.SisoError as e:
        return RedirectResponse(f"/taxi/ride/{ride_id}?err={quote(str(e))}", status_code=303)
    return RedirectResponse(f"/taxi/ride/{ride_id}", status_code=303)


@app.post("/taxi/ride/{ride_id}/step")
def taxi_step(ride_id: int, to: str = Form(...), session: Session = Depends(get_session), user: User = Depends(current_user)):
    try:
        taxi.advance(session, user, ride_id, to)
    except sv.SisoError as e:
        return RedirectResponse(f"/taxi/ride/{ride_id}?err={quote(str(e))}", status_code=303)
    return RedirectResponse(f"/taxi/ride/{ride_id}", status_code=303)


@app.post("/taxi/ride/{ride_id}/pay")
def taxi_pay(ride_id: int, session: Session = Depends(get_session), user: User = Depends(current_user)):
    try:
        taxi.pay(session, user, ride_id)
    except sv.SisoError as e:
        return RedirectResponse(f"/taxi/ride/{ride_id}?err={quote(str(e))}", status_code=303)
    return RedirectResponse(f"/taxi/ride/{ride_id}", status_code=303)


# ── 따릉이 타기(대여 → 주행 → 반납 → 결제) ──
@app.get("/bike", response_class=HTMLResponse)
def bike_page(request: Request, err: str = "", session: Session = Depends(get_session), user: User = Depends(current_user)):
    cur = bike.active(session, user.id)
    if cur and not err:
        return RedirectResponse(f"/bike/ride/{cur.id}", status_code=303)
    rows, src = bike.stations()
    rides = session.exec(select(BikeRide).where(BikeRide.user_id == user.id).order_by(BikeRide.id.desc())).all()[:3]
    return render(request, "bike.html", user=user, err=err, passes=bike.PASSES, stations=rows, src=src, rides=rides,
                  labels=bike.STEP_LABELS, drank=tr.drank_today(session, user.id, datetime.now()), drank_msg=bike.DRANK_MSG,
                  avail=sp.available(session, user), card=sp.default_card(session, user.id),
                  over=(bike.OVER_MIN, bike.OVER_FEE))


@app.post("/bike/rent")
def bike_rent(pass_key: str = Form(...), start: str = Form(""), bike_no: str = Form(""),
              session: Session = Depends(get_session), user: User = Depends(current_user)):
    try:
        ride = bike.rent(session, user, pass_key, start, bike_no, limit=bike.MAX_RIDES_PER_DAY if public.on() else None)
    except sv.SisoError as e:
        return RedirectResponse(f"/bike?err={quote(str(e))}", status_code=303)
    return RedirectResponse(f"/bike/ride/{ride.id}", status_code=303)


@app.get("/bike/ride/{ride_id}", response_class=HTMLResponse)
def bike_ride(ride_id: int, request: Request, err: str = "", session: Session = Depends(get_session),
              user: User = Depends(current_user)):
    try:
        ride = bike.get(session, user, ride_id)
    except sv.SisoError as e:
        raise HTTPException(404, str(e))
    rows, _ = bike.stations()
    return render(request, "bike_ride.html", user=user, ride=ride, err=err, labels=bike.STEP_LABELS, steps=bike.STEPS,
                  stations=rows, split=bike.split(session, user, ride) if ride.status == "returned" else None,
                  companies=sp.CARD_COMPANIES, over=(bike.OVER_MIN, bike.OVER_FEE),
                  now_over=bike.over_fee(ride.ride_min, ride.allowed_min))


@app.post("/bike/ride/{ride_id}/{action}")
def bike_action(ride_id: int, action: str, minutes: int = Form(0), end: str = Form(""), company: str = Form(""),
                last4: str = Form(""), session: Session = Depends(get_session), user: User = Depends(current_user)):
    try:
        if action == "forward":
            bike.forward(session, user, ride_id, minutes)
        elif action == "return":
            bike.give_back(session, user, ride_id, end)
        elif action == "cancel":
            bike.cancel(session, user, ride_id)
            return RedirectResponse("/bike", status_code=303)
        elif action == "card":
            bike.get(session, user, ride_id)
            sp.add_card(session, user, company, "따릉이 결제", last4)
        elif action == "pay":
            bike.pay(session, user, ride_id)
        else:
            raise HTTPException(404)
    except sv.SisoError as e:
        return RedirectResponse(f"/bike/ride/{ride_id}?err={quote(str(e))}", status_code=303)
    return RedirectResponse(f"/bike/ride/{ride_id}", status_code=303)


@app.post("/wallet/use")
def wallet_use(store_id: int = Form(...), amount: int = Form(...), session: Session = Depends(get_session),
               user: User = Depends(current_user)):
    store = session.get(Store, store_id)
    if not store:
        raise HTTPException(404)
    try:
        sv.use_coupon(session, user, store, amount)
    except sv.SisoError as e:
        return RedirectResponse(f"/wallet?err={e}", status_code=303)
    return RedirectResponse(f"/wallet?msg={store.name} 할인권 {amount:,}원을 사용했어요.", status_code=303)


# ── 7-1. 이용자 앱 확장: 이벤트·명소·예약·리뷰·내 활동 ────────────
@app.get("/app")
def app_root():
    return RedirectResponse("/", status_code=303)


@app.get("/app/events", response_class=HTMLResponse)
def app_events(request: Request, session: Session = Depends(get_session), user: User = Depends(current_user)):
    now = datetime.now()
    today = now.strftime("%Y-%m-%d")
    event = sv.get_event(session)
    ev = _live(seoul.events)
    ddp = seoul.with_details(list((ev["data"] or {}).get("events", [])) if ev["data"] else [])
    near = seoul.with_details([e for e in ua.events_near(event.lat, event.lng, 1500, today, 40)
                               if not any(k in e["place"] + e["title"] for k in ("DDP", "동대문디자인플라자"))])
    progress = ua.after_progress(session, user, now)
    my_event = sv.event_of(session, progress.get("checkin"))  # 애프터 카드는 인증한 행사 기준
    after = _checkin_result(session, my_event, my_event.qr_code)
    return render(request, "events.html", user=user, event=my_event, now=now, today=today, after=after,
                  progress=progress, event_ended=now >= my_event.end_at,
                  spots_today=ua.spot_visits_today(session, user.id, now), ddp=ddp, near=near[:15],
                  ev_src=ev["source"], ev_at=ev["at"], pb=pb,
                  deals=sorted((d for d in gr.hotdeals(session, user, now) if d["left"]), key=lambda d: d["siso"]))


@app.get("/app/spots", response_class=HTMLResponse)
def app_spots(request: Request, session: Session = Depends(get_session), user: User = Depends(current_user)):
    now = datetime.now()
    event = sv.get_event(session)
    spots = sorted((dict(s, dist_m=round(pb.haversine_m(event.lat, event.lng, s["lat"], s["lng"])))
                    for s in ua.spots()), key=lambda s: s["dist_m"])
    done = ua.spot_visits_today(session, user.id, now)
    return render(request, "spots.html", user=user, spots=spots, spots_json=json.dumps(spots, ensure_ascii=False),
                  done_ids=[v.spot_id for v in done], left=max(0, pb.SPOT_DAILY_MAX - len(done)), pb=pb)


@app.get("/app/spots/{spot_id}", response_class=HTMLResponse)
def app_spot(spot_id: int, request: Request, session: Session = Depends(get_session),
             user: User = Depends(current_user)):
    s = ua.spot(spot_id)
    if not s:
        raise HTTPException(404, "명소를 찾을 수 없어요.")
    now = datetime.now()
    done = ua.spot_visits_today(session, user.id, now)
    visited = next((v for v in done if v.spot_id == spot_id), None)
    return render(request, "spot.html", user=user, s=s, qr=ua.spot_qr(spot_id), visited=visited,
                  left=max(0, pb.SPOT_DAILY_MAX - len(done)), pb=pb,
                  stores=ua.stores_near(session, s["lat"], s["lng"], pb.SPOT_STORE_RADIUS_M, user.id, now))


@app.post("/api/spot-checkin")
async def api_spot_checkin(request: Request, session: Session = Depends(get_session),
                           user: User = Depends(current_user)):
    body = await request.json()
    try:
        v = ua.visit_spot(session, user, int(body.get("spot_id", 0)), str(body.get("qr", "")),
                          float(body.get("lat", 0) or 0), float(body.get("lng", 0) or 0),
                          bool(body.get("demo_location")))
    except (sv.SisoError, ValueError) as e:
        msg = str(e) if isinstance(e, sv.SisoError) else "값을 확인해 주세요."
        return JSONResponse({"ok": False, "message": msg}, 400)
    return {"ok": True, "message": f"{v.spot_name} 방문 인증! {v.siso:,}시소를 적립했어요."}


@app.post("/store/{store_id}/reserve")
def store_reserve(store_id: int, party_size: int = Form(...), visit_at: str = Form(...),
                  session: Session = Depends(get_session), user: User = Depends(current_user)):
    store = session.get(Store, store_id)
    if not store:
        raise HTTPException(404)
    try:
        r = ua.reserve(session, user, store, party_size, datetime.fromisoformat(visit_at))
    except (sv.SisoError, ValueError) as e:
        msg = str(e) if isinstance(e, sv.SisoError) else "시각을 확인해 주세요."
        return RedirectResponse(f"/store/{store_id}?err={msg}", status_code=303)
    crew = " · 4인 이상 크루" if r.party_size >= pb.CREW_MIN else ""
    return RedirectResponse(f"/store/{store_id}?msg={r.visit_at:%H:%M} {r.party_size}명 예약했어요{crew}. "
                            "영수증 인증 때 예약 방문으로 자동 체크돼요.", status_code=303)


@app.post("/store/{store_id}/review")
def store_review(store_id: int, rating: int = Form(5), text: str = Form(""),
                 session: Session = Depends(get_session), user: User = Depends(current_user)):
    store = session.get(Store, store_id)
    if not store:
        raise HTTPException(404)
    try:
        ua.add_review(session, user, store, rating, text)
    except sv.SisoError as e:
        return RedirectResponse(f"/store/{store_id}?err={e}#reviews", status_code=303)
    return RedirectResponse(f"/store/{store_id}?msg=리뷰를 남겼어요.#reviews", status_code=303)


@app.get("/app/me", response_class=HTMLResponse)
def app_me(request: Request, session: Session = Depends(get_session), user: User = Depends(current_user)):
    return render(request, "me.html", user=user, act=ua.my_activity(session, user))


# ── 8. 점주 ──────────────────────────────────────────────
@app.get("/owner", response_class=HTMLResponse, dependencies=[Depends(require_staff)])
def owner(request: Request, store: str = "", msg: str = "", session: Session = Depends(get_session)):
    store = int(store) if store.isdigit() else None
    stores = session.exec(select(Store).order_by(Store.id)).all()
    q = select(Receipt).order_by(Receipt.created_at.desc())
    if store:
        q = q.where(Receipt.store_id == store)
    receipts = session.exec(q).all()
    names = {s.id: s.name for s in stores}
    pending = [r for r in receipts if r.status == "pending"]
    done = [r for r in receipts if r.status != "pending"][:20]
    current = session.get(Store, store) if store else None
    users = {u.id: u.name for u in session.exec(select(User)).all()}
    ctx = dict(stores=stores, pending=pending, done=done, names=names, users=users, current=current, msg=msg,
               vacancy_levels=pb.VACANCY_LEVELS, pb=pb)
    if current:
        ctx.update(_owner_dashboard(session, current))
    return render(request, "owner.html", **ctx)


def _chart(series: dict, w: int = 480, h: int = 220) -> dict:
    """페이백률 변화 선 그래프의 좌표(서버에서 계산해 SVG로 그린다)."""
    pts = series["points"]
    if not pts:
        return {}
    pad_l, pad_r, pad_t, pad_b = 40, 12, 36, 26
    lo = 0
    hi = max(700, max(p["bp"] for p in pts) + 50)
    xs = lambda i: pad_l + (w - pad_l - pad_r) * i / max(1, len(pts) - 1)  # noqa: E731
    ys = lambda bp: pad_t + (h - pad_t - pad_b) * (1 - (bp - lo) / (hi - lo))  # noqa: E731
    idx = {p["t"]: i for i, p in enumerate(pts)}

    def step_path(sel):
        d = ""
        for i in sel:
            x, y = xs(i), ys(pts[i]["bp"])
            d += (f"M{x:.1f},{y:.1f}" if not d else f"H{x:.1f}V{y:.1f}")
        return d
    past = [i for i, p in enumerate(pts) if p["past"]]
    future = [i for i, p in enumerate(pts) if not p["past"]]
    if past and future:
        future = [past[-1]] + future
    def x_for(t):
        hh, mm = map(int, t.split(":"))
        first_h, first_m = map(int, pts[0]["t"].split(":"))
        i = ((hh * 60 + mm) - (first_h * 60 + first_m)) / 15
        return xs(i) if 0 <= i <= len(pts) - 1 else None
    marks = [dict(m, x=x_for(m["t"])) for m in series["marks"]]
    return dict(w=w, h=h, past=step_path(past), future=step_path(future),
                yticks=[dict(y=ys(v), label=pb.RateBreakdown.pct(v)) for v in range(0, hi + 1, 200)],
                xticks=[dict(x=xs(i), label=p["t"]) for i, p in enumerate(pts) if p["t"].endswith(":00")
                        and int(p["t"][:2]) % 2 == 1],
                marks=[m for m in marks if m["x"] is not None], now_x=x_for(series["now"]),
                pts=[dict(x=xs(i), y=ys(p["bp"]), t=p["t"], v=pb.RateBreakdown.pct(p["bp"]), level=p["level"],
                          post=p["post"]) for i, p in enumerate(pts)], base_y=ys(0), left=pad_l, right=w - pad_r)


def _owner_dashboard(session: Session, store: Store) -> dict:
    now = datetime.now()
    event = sv.get_event(session)
    level, source = sv.congestion(session)
    sales = _all_sales(session)
    sc = sv.store_scores(session, store, now, level, sales)
    enabled = sv.enabled_actions(store)
    promo = sv.promo_for(store, now)
    now_rate = pb.compute_rate(is_franchise=store.is_franchise, s=sc["s"], actions_used=set(),
                               actions_enabled=enabled, promo_bp=promo)
    best = pb.compute_rate(is_franchise=store.is_franchise, s=sc["s"], actions_used=enabled,
                           actions_enabled=enabled, after=sc["in_venue"], promo_bp=promo,
                           linked=rules.is_linked(session, event))
    series = fin.rate_series(session, store, now, start_hour=min(15, now.hour))
    to_end = event.end_at - now
    base = pb.STORE_BASE_BP  # 가게 부담 기본(기본 4% 중 가게 2%)
    return dict(
        sc=sc, now_rate=now_rate, best=best, enabled=enabled, level=level, source=source,
        pop=citydata.last_population(), event=event, now=now,
        after_in=to_end if to_end.total_seconds() > 0 else None, post_event=sv.in_post_event_window(event, now),
        rank=areas.area_rank(store.sales_area), shares=areas.time_shares(store.sales_area),
        near_events=ua.events_near(store.lat, store.lng, 1000, now.strftime("%Y-%m-%d"), 5),
        reservations=ua.store_reservations(session, store.id, now), month=fin.store_month(session, store, now),
        chart=_chart(series), series=series, burden_base=base,
        promo_max=max(0, min(pb.PROMO_MAX_BP, pb.STORE_BURDEN_MAX_BP - base - pb.ACTION_BP * len(enabled))),
        users_all={u.id: u.name for u in session.exec(select(User)).all()},
        store_reviews=_store_review_summary(session, store),
        hotdeal=gr.store_hotdeals(session, store, now), plan=gr.plan_of(store),
    )


def _store_review_summary(session: Session, store: Store) -> dict:
    """사장님 화면 '우리 가게 리뷰': 최근 리뷰, 평균 별점, 별점별 개수."""
    rows = list(session.exec(select(Review).where(Review.store_id == store.id)
                             .order_by(Review.created_at.desc())).all())
    dist = {n: sum(1 for r in rows if r.rating == n) for n in range(5, 0, -1)}
    avg = round(sum(r.rating for r in rows) / len(rows), 1) if rows else None
    return dict(rows=rows[:30], count=len(rows), avg=avg, dist=dist,
                rewarded=sum(1 for r in rows if r.rewarded))


def _back(store: Optional[int], msg: str) -> RedirectResponse:
    q = f"?store={store}&msg={msg}" if store else f"?msg={msg}"
    return RedirectResponse(f"/owner{q}", status_code=303)


@app.post("/owner/receipt/{receipt_id}/{action}", dependencies=[Depends(require_staff)])
def owner_action(receipt_id: int, action: str, back_store: str = Form(""),
                 session: Session = Depends(get_session)):
    r = session.get(Receipt, receipt_id)
    if not r:
        raise HTTPException(404)
    try:
        if action == "approve":
            r = sv.approve_receipt(session, r)
            msg = f"영수증 #{r.id} 승인, {r.siso + r.multi_bonus:,}시소 지급"
        elif action == "reject":
            sv.reject_receipt(session, r)
            msg = f"영수증 #{r.id} 거절"
        elif action == "refund":
            sv.refund_receipt(session, r)
            msg = f"영수증 #{r.id} 환불 처리, 시소 회수"
        else:
            raise HTTPException(400)
    except sv.SisoError as e:
        msg = str(e)
    return _back(int(back_store) if back_store.isdigit() else None, msg)


@app.post("/owner/store/{store_id}", dependencies=[Depends(require_staff)])
def owner_store(store_id: int, vacancy: str = Form(...), reservations: str = Form(""),
                opt_reservation: bool = Form(False), opt_crew: bool = Form(False), opt_review: bool = Form(False),
                promo_bp: str = Form(""), promo_from: str = Form(""), promo_to: str = Form(""),
                session: Session = Depends(get_session)):
    s = session.get(Store, store_id)
    if not s:
        raise HTTPException(404)
    if vacancy in pb.VACANCY_LEVELS:
        s.vacancy = vacancy
    s.reservations = int(reservations) if reservations.strip().isdigit() else None
    s.opt_reservation, s.opt_crew, s.opt_review = opt_reservation, opt_crew, opt_review
    note = ""
    if promo_bp.strip().isdigit():
        base = pb.STORE_BASE_BP
        room = pb.STORE_BURDEN_MAX_BP - base - pb.ACTION_BP * len(sv.enabled_actions(s))
        want = int(promo_bp)
        s.promo_bp = max(0, min(want, pb.PROMO_MAX_BP, room))
        if s.promo_bp < want:
            note = f" (가게 부담 상한 5% 때문에 가게 선택 가산을 {pb.RateBreakdown.pct(s.promo_bp)}p로 맞췄어요)"
    if promo_from.isdigit() and promo_to.isdigit() and 0 <= int(promo_from) < int(promo_to) <= 24:
        s.promo_from, s.promo_to = int(promo_from), int(promo_to)
    session.add(s)
    session.commit()
    return _back(store_id, f"{s.name} 설정을 저장했어요{note}")



# ── 8-1. 입점·요금 안내(12/18 v7): 시장 조사 근거와 요금제 ─────────────
@app.get("/owner/plans", response_class=HTMLResponse, dependencies=[Depends(require_staff)])
def owner_plans(request: Request, store: str = "", msg: str = "", session: Session = Depends(get_session)):
    current = session.get(Store, int(store)) if store.isdigit() else None
    return render(request, "owner_plans.html", stores=session.exec(select(Store).order_by(Store.id)).all(),
                  current=current, plan=gr.plan_of(current) if current else None, plans=gr.PLANS,
                  basis=gr.PLAN_BASIS, market=gr.MARKET, restaurant=gr.RESTAURANT, fees=gr.fee_rows(),
                  appeals=gr.APPEALS, monthly_profit=gr.MONTHLY_PROFIT, ticket=gr.TICKET, contrib=gr.CONTRIB,
                  card_merchants=gr.CARD_MERCHANTS, sponsor_daily=gr.SPONSOR_DAILY, store_ad_daily=gr.STORE_AD_DAILY,
                  msg=msg)


@app.post("/owner/plan/{store_id}", dependencies=[Depends(require_staff)])
def owner_plan(store_id: int, plan: str = Form(...), session: Session = Depends(get_session)):
    st = _store_or_404(session, store_id)
    try:
        gr.set_plan(session, st, plan)
    except sv.SisoError as e:
        return RedirectResponse(f"/owner/plans?store={store_id}&msg={quote(str(e))}", status_code=303)
    done = f"{st.name} 요금제를 {gr.plan_of(st)['name']}(으)로 바꿨어요."
    return RedirectResponse(f"/owner/plans?store={store_id}&msg={quote(done)}", status_code=303)


@app.post("/owner/hotdeal/use", dependencies=[Depends(require_staff)])
def owner_hotdeal_use(store_id: int = Form(...), code: str = Form(...), session: Session = Depends(get_session)):
    """사장님 화면: 손님이 불러 준 6자리 핫딜 번호로 사용 처리."""
    st = _store_or_404(session, store_id)
    code = "".join(ch for ch in code if ch.isdigit())
    v = session.exec(select(HotdealVoucher).where(HotdealVoucher.store_id == st.id, HotdealVoucher.code == code)
                     .order_by(HotdealVoucher.created_at.desc())).first()
    try:
        if not v:
            raise sv.SisoError(f"우리 가게 핫딜 번호 {code or '(빈 값)'}를 찾지 못했어요.")
        gr.use_voucher(session, v, st.id)
        msg = f"핫딜 {v.title} 사용 처리(번호 {v.code})"
    except sv.SisoError as e:
        msg = str(e)
    return RedirectResponse(f"/owner?store={st.id}&msg={quote(msg)}#hotdeal", status_code=303)


# ── 9. 시연 운영 보조(/ops): 노트북에서만 ────────────────────
def require_ops(request: Request) -> None:
    """현장 와이파이의 다른 기기가 시소를 넣지 못하게 노트북(localhost)에서만 연다. PIN이 있으면 PIN도.
    공개 시연 모드에서는 누구나 읽기(GET)만 하고, 데이터를 바꾸는 요청은 모두 막는다."""
    if public.on():
        if public.is_operator(request):  # 발표 노트북(운영자 키): 공개 서버에서도 운영 조작
            return
        if request.method not in ("GET", "HEAD"):
            raise HTTPException(403, "운영 화면은 읽기만 할 수 있어요.")
        return
    if not ops.is_local(request.client.host if request.client else None):
        raise HTTPException(403, "운영 보조 화면은 노트북에서 http://localhost:8000/ops 로만 열 수 있어요.")
    require_staff(request)


def _ops(msg: str = "", err: str = "", **extra) -> RedirectResponse:
    q = "&".join(f"{k}={quote(str(v))}" for k, v in dict(msg=msg, err=err, **extra).items() if v)
    return RedirectResponse(f"/ops{'?' + q if q else ''}", status_code=303)


# ── 9. 예전 운영 대시보드(/admin): 노트북이면 운영 보조, 그 밖은 사장님 화면으로 ─────────
@app.get("/admin", dependencies=[Depends(require_staff)])
def admin(request: Request):
    if public.on():
        return RedirectResponse("/ops?tab=perf", status_code=307)
    if not ops.is_local(request.client.host if request.client else None):
        return RedirectResponse("/owner", status_code=307)
    keep = {k: v for k, v in request.query_params.items() if k in ("msg", "rule_err")}
    tab = "rules" if "rule_err" in keep else "perf"
    q = "&".join(f"{k}={quote(v)}" for k, v in keep.items())
    return RedirectResponse(f"/ops?tab={tab}{'&' + q if q else ''}", status_code=307)


def _ops_data(request: Request, session: Session) -> dict:
    """운영 보조의 성과·정산 / 규칙·부정 방지 / 점포 점수 탭에 쓰는 값(예전 운영 대시보드)."""
    now = datetime.now()
    event = sv.get_event(session)
    level, source = sv.congestion(session)
    sales = _all_sales(session)
    stores = session.exec(select(Store).order_by(Store.id)).all()
    receipts = session.exec(select(Receipt)).all()
    ledger = session.exec(select(Ledger)).all()

    rows, alleys = [], {}
    for s in stores:
        sc = sv.store_scores(session, s, now, level, sales)
        normal = pb.compute_rate(is_franchise=s.is_franchise, s=sc["s"], actions_used=set(),
                                 promo_bp=sv.promo_for(s, now))
        after = pb.compute_rate(is_franchise=s.is_franchise, s=sc["s"], actions_used=set(), after=sc["in_venue"],
                                promo_bp=sv.promo_for(s, now), linked=rules.is_linked(session, sv.get_event(session)))
        mine = [r for r in receipts if r.store_id == s.id and r.status == "approved"]
        row = dict(store=s, sc=sc, normal=normal.total_bp, after=after.total_bp,
                   month_bonus=sv.store_bonus_in_month(session, s.id, now), receipts=len(mine),
                   amount=sum(r.amount for r in mine))
        rows.append(row)
        alleys.setdefault(s.alley, []).append(row)
    alley_rows = [dict(alley=a, n=len(v), s=sum(r["sc"]["s"] for r in v) / len(v),
                       normal=sum(r["normal"] for r in v) / len(v), receipts=sum(r["receipts"] for r in v),
                       amount=sum(r["amount"] for r in v)) for a, v in alleys.items()]
    alley_rows.sort(key=lambda x: -x["s"])

    approved = [r for r in receipts if r.status == "approved"]
    budget = sv.daily_budget(session)
    spent = sv.budget_spent_on(session, now.date())
    totals = dict(
        submitted=len(receipts), pending=sum(1 for r in receipts if r.status == "pending"), approved=len(approved),
        amount=sum(r.amount for r in approved), fee=sum(pb.fee_for(r.amount) for r in approved),
        issued=sum(l.amount for l in ledger if l.kind in ua.EARN_KINDS),
        used=-sum(l.amount for l in ledger if l.kind == "use"),
        clawed=-sum(l.amount for l in ledger if l.kind == "clawback"),
        bonus=sum(r.bonus_siso + r.multi_bonus for r in approved),
    )
    funnel = sv.funnel(session)
    top = funnel[0]["users"] or 0
    for i, f in enumerate(funnel):
        prev = funnel[i - 1]["users"] if i else None
        f["from_prev"] = (f["users"] / prev * 100) if prev else None
        f["from_top"] = (f["users"] / top * 100) if top else None
    logs = session.exec(select(StepLog).order_by(StepLog.at.desc()).limit(30)).all()
    return dict(rows=rows, alley_rows=alley_rows, totals=totals, budget=budget, spent=spent, funnel=funnel,
                  step_logs=logs, now=now, user_count=len(session.exec(select(User.id)).all()),
                  users={u.id: u.name for u in session.exec(select(User)).all()},
                  api_on=bool(os.getenv("SEOUL_API_KEY", "").strip()),
                  kpi=fin.kpis(session, now), targets=fin.TARGETS, funding=fin.funding(session, now),
                  funders=fin.FUNDERS, settle=fin.settlement(session, now), fee_waived=fin.fee_waived(session),
                  rules_vals=rules.load(session), rule_fields=rules.FIELDS,
                  rule_events=session.exec(select(Event)).all(), linked_codes=rules.linked_codes(session), fraud=fin.fraud(session),
                  rule_err=request.query_params.get("rule_err", ""),
                  break_even=fin.BREAK_EVEN_NEW_SHARE, taxi_total=taxi.total_used(session), bike_total=bike.total_used(session),
                  revenue=gr.revenue(session, now), plans=gr.PLANS)


@app.get("/owner/layers/areas.geojson", dependencies=[Depends(require_staff)])
def owner_layer_areas():
    p = BASE.parent / "data" / "derived" / "areas_seoul.geojson"
    if not p.exists():
        raise HTTPException(404, "scripts/build_area_layer.py를 먼저 실행해 주세요.")
    return FileResponse(p, media_type="application/geo+json")


@app.get("/owner/layers/live.json", dependencies=[Depends(require_staff)])
def owner_layer_live(session: Session = Depends(get_session)):
    """사장님 지도용. 다른 가게는 고객 앱에도 보이는 공개 정보(이름·골목·위치·지금 페이백률)만 준다."""
    now = datetime.now()
    level, _ = sv.congestion(session)
    sales = _all_sales(session)
    stores = []
    for s in session.exec(select(Store).order_by(Store.id)).all():
        sc = sv.store_scores(session, s, now, level, sales)
        rate = pb.compute_rate(is_franchise=s.is_franchise, s=sc["s"], actions_used=set(),
                               promo_bp=sv.promo_for(s, now))
        stores.append(dict(id=s.id, name=s.name, alley=s.alley, lat=s.lat, lng=s.lng, rate=rate.total_bp))
    pl = _live(live_places)
    today = now.strftime("%Y-%m-%d")
    events = [dict(e, ongoing=e["start"] <= today) for e in ua.events_all(today)]
    return dict(stores=stores, places=pl["data"] or [], places_src=pl["source"],
                places_at=pl["at"].strftime("%H:%M") if pl["at"] else None,
                events=events, spots=ua.spots(), event=dict(lat=sv.get_event(session).lat,
                                                             lng=sv.get_event(session).lng,
                                                             r=sv.get_event(session).radius_m))


@app.post("/admin/rules", dependencies=[Depends(require_ops)])
async def admin_rules(request: Request, session: Session = Depends(get_session)):
    raw = await request.form()
    form = dict(raw)
    form["linked"] = raw.getlist("linked")
    if form.get("action") == "reset":
        rules.reset(session)
        return _ops(msg="규칙을 기획안 기본값으로 되돌렸어요", tab="rules")
    errs = rules.save(session, form)
    if errs:
        return _ops(tab="rules", rule_err=" / ".join(errs))
    return _ops(msg="규칙을 바꿨어요. 지금부터 모든 화면에 반영돼요", tab="rules")


@app.post("/admin/fee", dependencies=[Depends(require_ops)])
def admin_fee(waived: str = Form("0"), session: Session = Depends(get_session)):
    set_setting(session, "fee_waived", "1" if waived == "1" else "0")
    return _admin("SISO 수수료 1.5%를 " + ("시범 4주 면제로 바꿨어요" if waived == "1" else "받는 것으로 바꿨어요"))


def _admin(msg: str, tab: str = "perf") -> RedirectResponse:
    return _ops(msg=msg, tab=tab)


@app.post("/admin/congestion", dependencies=[Depends(require_ops)])
def admin_congestion(level: str = Form(...), session: Session = Depends(get_session)):
    if level in pb.CONGESTION_LEVELS:
        set_setting(session, "congestion_mock", level)
    return _admin(f"혼잡도 값을 '{level}'(으)로 바꿨어요", tab="demo")


@app.post("/admin/budget", dependencies=[Depends(require_ops)])
def admin_budget(budget: str = Form(...), session: Session = Depends(get_session)):
    digits = "".join(ch for ch in budget if ch.isdigit())
    if digits:
        set_setting(session, "daily_budget", digits)
    return _admin(f"하루 가산 예산을 {int(digits or 0):,}시소로 바꿨어요")


@app.post("/admin/end-event-now", dependencies=[Depends(require_ops)])
def admin_end_event(session: Session = Depends(get_session)):
    event = sv.get_event(session)
    event.end_at = datetime.now().replace(microsecond=0)
    session.add(event)
    session.commit()
    return _admin("행사 종료를 지금으로 바꿨어요. 2시간 동안 행사장 1km 안 B = 1이에요", tab="demo")


@app.post("/admin/restore-event", dependencies=[Depends(require_ops)])
def admin_restore_event(session: Session = Depends(get_session)):
    for event in [sv.get_event(session)] + sv.demo_events(session):
        event.end_at = default_event_end()
        session.add(event)
    session.commit()
    return _admin("행사 종료 시각을 오늘 21:00으로 되돌렸어요", tab="demo")


@app.post("/admin/reset", dependencies=[Depends(require_ops)])
def admin_reset():
    reset(engine)
    return _admin("데이터를 초기화했어요(점포·행사·데모 이용자 다시 생성, 잔액 0)", tab="demo")

OPS_TABS = {"demo": "운영 조작", "perf": "성과·정산", "rules": "규칙·부정 방지", "stores": "점포 점수"}


def _app_url(path: str) -> str:
    """휴대폰이 열 주소: 공개 서버면 공개 주소, 노트북이면 https://노트북IP:8443."""
    return public.PUBLIC_URL + path if public.on() else ops.app_url(path)


@app.get("/ops/key", include_in_schema=False)
def ops_key(k: str = ""):
    """공개 서버 운영자 키: 맞으면 이 브라우저에 운영자 쿠키(24시간)를 심고 운영 화면으로."""
    if not public.on():
        return RedirectResponse("/ops", status_code=303)
    if not public.ops_key_ok(k):
        return HTMLResponse("<p style='font:16px sans-serif;padding:24px'>운영자 키가 맞지 않아요. 발표 노트북에서 "
                            "SISO_운영화면_열기.bat 으로 열어 주세요.</p>", 403)
    r = RedirectResponse("/ops", status_code=303)
    r.set_cookie(public.OPS_COOKIE, public.ops_cookie_for(k.strip()), max_age=24 * 3600, httponly=True, secure=True,
                 samesite="lax")
    return r


@app.get("/ops/key/check", include_in_schema=False)
def ops_key_check(k: str = ""):
    """노트북 스크립트가 어느 키가 맞는지 미리 물어본다(쿠키는 심지 않음)."""
    return {"ok": public.on() and public.ops_key_ok(k)}


@app.get("/ops/key/out", include_in_schema=False)
def ops_key_out():
    r = RedirectResponse("/ops", status_code=303)
    r.delete_cookie(public.OPS_COOKIE)
    return r


@app.get("/ops", response_class=HTMLResponse, dependencies=[Depends(require_ops)])
def ops_page(request: Request, tab: str = "demo", session: Session = Depends(get_session),
             user: User = Depends(current_user)):
    operator = public.is_operator(request)
    tabs = {k: v for k, v in OPS_TABS.items() if k != "demo"} if public.on() and not operator else OPS_TABS
    tab = tab if tab in tabs else next(iter(tabs))
    join = request.query_params.get("join", "") if (not public.on() or operator) else ""
    join_user = ops.redeem_join(session, join) if join else None
    join_url = _app_url(f"/join/{join}") if join_user else ""
    level, source = sv.congestion(session)
    event = sv.get_event(session)
    now = datetime.now()
    return render(request, "ops.html", me=user, accounts=ops.accounts(session), app_url=_app_url("/customer"),
                  app_qr=Markup(ops.qr_svg(_app_url("/customer"))), join_user=join_user, join_url=join_url,
                  join_qr=Markup(ops.qr_svg(join_url)) if join_url else "", ip=ops.lan_ip(),
                  install_url=_install_url(request), install_qr=Markup(ops.qr_svg(_install_url(request))),
                  install_apps=inst.apps(),
                  logs=session.exec(select(OpsLog).order_by(OpsLog.id.desc()).limit(15)).all(),
                  stores=session.exec(select(Store).order_by(Store.id)).all(), levels=pb.CONGESTION_LEVELS,
                  level=level, source=source, event=event, post_event=sv.in_post_event_window(event, now),
                  demo_events=[dict(code=e.qr_code, name=e.name, venue=e.venue, end=e.end_at,
                                    after=sv.in_post_event_window(e, now)) for e in sv.demo_events(session)],
                  pending=len(session.exec(select(Receipt.id).where(Receipt.status == "pending")).all()),
                  msg=request.query_params.get("msg", ""), err=request.query_params.get("err", ""),
                  tab=tab, tabs=tabs, **(_ops_data(request, session) if tab != "demo" else {}))


@app.get("/ops/print", response_class=HTMLResponse, dependencies=[Depends(require_ops)])
def ops_print(request: Request):
    url = _app_url("/customer")
    iurl = _install_url(request)
    return render(request, "ops_print.html", url=url, qr=Markup(ops.qr_svg(url)),
                  install_url=iurl, install_qr=Markup(ops.qr_svg(iurl)))


# ── 안드로이드 앱 설치(/install) ─────────────────────────────
def _http_url(request: Request, path: str) -> str:
    """설치·업데이트 링크: 노트북 서버면 인증서 경고가 없는 http 짝 포트 절대 주소, 공개 체험판(진짜 인증서)이면 그대로."""
    if public.on():
        return path
    host = (request.url.hostname or "").lower()
    if host != "localhost" and not inst.valid_server(f"{host}:1"):
        host = ops.lan_ip()
    return f"http://{host}:{inst.http_port(request.url.port, request.url.scheme)}{path}"


def _install_url(request: Request) -> str:
    """처음 보는 휴대폰이 인증서 경고 없이 열도록 http 주소로 만든다. 포트는 요청이 들어온 서버의 짝.
    공개 서버면 공개 주소의 /install."""
    if public.on():
        return public.PUBLIC_URL + "/install"
    return f"http://{ops.lan_ip()}:{inst.http_port(request.url.port, request.url.scheme)}/install"


@app.get("/install", response_class=HTMLResponse)
def install_page(request: Request):
    if request.url.scheme == "https" and not public.on():  # 노트북 https(자체 인증서) → 경고 없는 http 짝으로
        return RedirectResponse(_http_url(request, "/install"), status_code=307)
    host = (request.url.hostname or "").lower()
    if host != "localhost" and not inst.valid_server(f"{host}:1"):
        host = ops.lan_ip()
    # 앱 1.0.4부터 기본 서버는 공개 서버. 공개 주소에서는 자동 설정이 필요 없고, 노트북 주소에서는 '노트북 서버로 연결'로 남긴다
    server = "" if public.on() else (inst.valid_server(f"{host}:{inst.https_port(request.url.port, request.url.scheme)}") or "")
    apps = inst.apps()
    for a in apps:
        a["link"] = inst.deep_link(a["key"], server)
        a["apk"] = _http_url(request, f"/install/{a['key']}.apk")
    return render(request, "install.html", apps=apps, server=server, public_server=public.PUBLIC_URL,
                  ios=inst.is_ios(request.headers.get("user-agent", "")),
                  mine=appver.app_in(request.headers.get("user-agent", "")))


@app.get("/install/{name}")
def install_apk(name: str):
    flavor = name[:-4] if name.endswith(".apk") else ""
    path = inst.apk_path(flavor)
    if path is None:
        raise HTTPException(404, "앱 파일이 없어요.")
    return FileResponse(path, media_type="application/vnd.android.package-archive",
                        filename=inst.download_name(flavor), headers={"Cache-Control": "no-store"})


@app.post("/ops/adjust", dependencies=[Depends(require_ops)])
def ops_adjust(user_id: int = Form(...), amount: str = Form(...), sign: str = Form("+"), memo: str = Form(""),
               session: Session = Depends(get_session)):
    u = session.get(User, user_id)
    digits = "".join(ch for ch in amount if ch.isdigit())
    if not u or not digits:
        return _ops(err="계정과 금액을 확인해 주세요.")
    n = int(digits) * (-1 if sign == "-" else 1)
    try:
        ops.adjust(session, u, n, memo)
    except sv.SisoError as e:
        return _ops(err=str(e))
    return _ops(msg=f"{u.name} {n:+,}시소 (잔액 {u.balance:,})")


@app.post("/ops/undo", dependencies=[Depends(require_ops)])
def ops_undo(session: Session = Depends(get_session)):
    try:
        what = ops.undo_last_adjust(session)
    except sv.SisoError as e:
        return _ops(err=str(e))
    return _ops(msg=f"되돌렸어요: {what}")


@app.post("/ops/rename", dependencies=[Depends(require_ops)])
def ops_rename(user_id: int = Form(...), name: str = Form(...), session: Session = Depends(get_session)):
    u = session.get(User, user_id)
    try:
        ops.rename(session, u, name)
    except (sv.SisoError, AttributeError):
        return _ops(err="별명을 확인해 주세요.")
    return _ops(msg=f"별명을 '{u.name}'(으)로 바꿨어요")


@app.post("/ops/demo-user", dependencies=[Depends(require_ops)])
def ops_demo_user(name: str = Form(""), session: Session = Depends(get_session)):
    u = ops.create_demo_user(session, name)
    return _ops(msg=f"'{u.name}' 계정을 만들었어요. 아래 QR을 휴대폰으로 찍으면 이 계정으로 붙어요.", join=ops.join_code(session, u))


@app.post("/ops/link", dependencies=[Depends(require_ops)])
def ops_link(user_id: int = Form(...), session: Session = Depends(get_session)):
    u = session.get(User, user_id)
    if not u:
        return _ops(err="계정을 찾을 수 없어요.")
    ops.record(session, "접속 링크 만들기", u.name)
    return _ops(msg=f"'{u.name}' 접속 QR이에요.", join=ops.join_code(session, u))


@app.get("/join/{code}")
def join(code: str, request: Request, session: Session = Depends(get_session)):
    """운영 보조에서 만든 QR: 이 기기를 그 계정에 붙인다(12시간 안)."""
    u = ops.redeem_join(session, code)
    if not u:
        return HTMLResponse("<p style='font:16px sans-serif;padding:24px'>링크가 만료됐어요. 운영 보조 화면에서 새 QR을 만들어 주세요.</p>", 410)
    request.state.siso_token = u.token  # 기기 쿠키는 미들웨어가 이 값으로 새로 심는다
    return RedirectResponse("/", status_code=303)


@app.post("/ops/scenario", dependencies=[Depends(require_ops)])
def ops_scenario(action: str = Form(...), user_id: int = Form(0), store_id: int = Form(1), amount: str = Form("40000"),
                 level: str = Form(""), ride: str = Form("subway"), confirm: str = Form(""),
                 session: Session = Depends(get_session)):
    u = session.get(User, user_id) if user_id else None
    need_user = {"checkin", "receipt", "ride"}
    if action in need_user and not u:
        return _ops(err="계정을 먼저 골라 주세요.")
    try:
        if action == "checkin":
            ops.demo_checkin(session, u)
            return _ops(msg=f"{u.name}: 관람 QR 인증 완료(행사장 위치). 2시간 동안 관람 후 가산")
        if action.startswith("end_event:"):  # 시연 행사 하나만 종료를 지금으로
            ev = sv.checkin_event(session, action.split(":", 1)[1])
            if not ev:
                return _ops(err="행사를 찾을 수 없어요.")
            ev.end_at = datetime.now().replace(microsecond=0); session.add(ev); session.commit()
            ops.record(session, "행사 종료를 지금으로", f"{ev.name} ({ev.qr_code})")
            return _ops(msg=f"{ev.name}({ev.qr_code}) 종료를 지금으로 바꿨어요. 애프터 2시간 시작")
        if action == "end_event":
            ev = sv.get_event(session); ev.end_at = datetime.now().replace(microsecond=0); session.add(ev); session.commit()
            ops.record(session, "행사 종료를 지금으로")
            return _ops(msg="행사 종료를 지금으로 바꿨어요. 애프터 2시간 시작")
        if action == "restore_event":  # 대표 행사와 시연 행사 모두 오늘 21:00로
            for ev in [sv.get_event(session)] + sv.demo_events(session):
                ev.end_at = default_event_end(); session.add(ev)
            session.commit()
            ops.record(session, "행사 종료 21:00로 되돌리기")
            return _ops(msg="행사 종료를 오늘 21:00으로 되돌렸어요")
        if action == "receipt":
            store = session.get(Store, store_id)
            amt = int("".join(ch for ch in amount if ch.isdigit()) or 0)
            r = sv.submit_receipt(session, user_id=u.id, store=store, amount=amt,
                                  approval_no=f"OPS{secrets.randbelow(10**8):08d}", paid_at=datetime.now())
            ops.record(session, "영수증 대기 만들기", f"{u.name} · {store.name} {amt:,}원")
            return _ops(msg=f"{u.name} · {store.name} {amt:,}원 영수증이 점주 승인 대기로 들어갔어요(예정 {_pct(r.rate_bp)})")
        if action == "approve_all":
            rs = session.exec(select(Receipt).where(Receipt.status == "pending")).all()
            for r in rs:
                sv.approve_receipt(session, r)
            ops.record(session, "점주 승인 모두", f"{len(rs)}건")
            return _ops(msg=f"대기 영수증 {len(rs)}건을 모두 승인했어요")
        if action == "ride":
            entry, _ = tr.pay(session, u, ride)  # 12/18 v9: 지하철·버스는 막혀 있다(SisoError)
            ops.record(session, "교통 탑승 발생", f"{u.name} · {entry.memo}")
            return _ops(msg=f"{u.name}: {tr.FARES[ride][0]} 탑승 → {-entry.amount:,}시소 차감(잔액 {u.balance:,})")
        if action == "sample_on":
            n = sample.seed(session)
            ops.record(session, "예시 데이터 넣기", f"예시 이용자 {n}명 · 오늘 저녁 하루치")
            return _ops(msg=f"예시 데이터 {n}명분을 넣었어요. 운영자·사장님 화면에 '예시 데이터' 표시가 붙어요.")
        if action == "sample_off":
            n = sample.remove(session)
            ops.record(session, "예시 데이터 빼기", f"{n}명분 삭제")
            return _ops(msg=f"예시 데이터 {n}명분을 뺐어요. 실제 체험 기록만 남았어요.")
        if action == "congestion":
            if level in pb.CONGESTION_LEVELS:
                set_setting(session, "congestion_mock", level)
                ops.record(session, "혼잡도 바꾸기", level)
            return _ops(msg=f"DDP 혼잡도를 '{level}'(으)로 바꿨어요")
        if action in ("reset", "prepare"):
            if confirm != "yes":
                return _ops(err="확인 창에서 '확인'을 눌러야 초기화돼요.")
            reset(engine)
            with Session(engine) as s2:
                ops.record(s2, "처음 상태로 준비" if action == "prepare" else "데이터 초기화",
                           "점포·행사·규칙 기본값, 행사 종료 21:00, 이용자·잔액 0")
            return _ops(msg="준비 완료: 데이터를 처음 상태로 돌리고 행사 종료를 21:00으로 맞췄어요. 대본 0:00부터 시작하면 돼요."
                        if action == "prepare" else "데이터를 초기화했어요")
    except sv.SisoError as e:
        return _ops(err=str(e))
    return _ops(err="알 수 없는 동작이에요.")


# ── 10. 시소 페이 · 가게 쿠폰 (고객 앱, 모두 시연용 모의 결제) ─────────────────
def _back_pay(msg: str = "", err: str = "", to: str = "/pay") -> RedirectResponse:
    q = "&".join(f"{k}={quote(v)}" for k, v in (("msg", msg), ("err", err)) if v)
    path, _, frag = to.partition("#")
    return RedirectResponse(f"{path}{'?' + q if q else ''}{'#' + frag if frag else ''}", status_code=303)


@app.get("/pay", response_class=HTMLResponse)
def pay_home(request: Request, msg: str = "", err: str = "", session: Session = Depends(get_session),
             user: User = Depends(current_user)):
    return render(request, "pay.html", user=user, msg=msg, err=err, cards=sp.cards(session, user.id),
                  companies=sp.CARD_COMPANIES, avail=sp.available(session, user), held=sp.held(session, user.id),
                  siso_first=sp.siso_first(session, user.id), demo_note=sp.DEMO_NOTE)


@app.post("/pay/card")
def pay_card_add(company: str = Form(...), nickname: str = Form(""), last4: str = Form(...),
                 session: Session = Depends(get_session), user: User = Depends(current_user)):
    try:
        c = sp.add_card(session, user, company, nickname, last4)
    except sv.SisoError as e:
        return _back_pay(err=str(e), to="/pay#cards")
    return _back_pay(msg=f"{sp.card_label(c)}를 등록했어요.", to="/pay#cards")


@app.post("/pay/card/{card_id}/{action}")
def pay_card_action(card_id: int, action: str, back: str = Form(""), session: Session = Depends(get_session),
                    user: User = Depends(current_user)):
    to = "/wallet#cards" if back == "wallet" else "/pay#cards"
    try:
        if action == "default":
            sp.set_default_card(session, user, card_id)
            return _back_pay(msg="대표 카드를 바꿨어요.", to=to)
        if action == "delete":
            sp.delete_card(session, user, card_id)
            return _back_pay(msg="카드를 지웠어요.", to=to)
    except sv.SisoError as e:
        return _back_pay(err=str(e), to=to)
    raise HTTPException(400)


@app.post("/pay/siso-first")
def pay_siso_first(on: str = Form("0"), session: Session = Depends(get_session), user: User = Depends(current_user)):
    sp.set_siso_first(session, user.id, on == "1")
    return _back_pay(msg="시소를 먼저 써요." if on == "1" else "시소는 쓰지 않고 카드로만 내요.")


@app.post("/pay/code")
def pay_code_open(session: Session = Depends(get_session), user: User = Depends(current_user)):
    pc = sp.open_code(session, user, "pay")
    return RedirectResponse(f"/pay/show/{pc.code}", status_code=303)


@app.get("/pay/show/{code}", response_class=HTMLResponse)
def pay_code_show(code: str, request: Request, session: Session = Depends(get_session),
                  user: User = Depends(current_user)):
    pc = session.exec(select(sp.PayCode).where(sp.PayCode.code == code, sp.PayCode.user_id == user.id)).first()
    if not pc:
        return RedirectResponse("/pay", status_code=303)
    coupon = session.get(sp.Coupon, pc.coupon_id) if pc.coupon_id else None
    store = session.get(Store, coupon.store_id) if coupon else None
    card = sp.default_card(session, user.id)
    return render(request, "pay_show.html", user=user, pc=pc, coupon=coupon, store=store, card=card,
                  barcode=Markup(code128_svg(pc.code)), qr=Markup(ops.qr_svg(pc.code)),
                  status=sp.code_status(session, user, pc.code), avail=sp.available(session, user),
                  siso_first=sp.siso_first(session, user.id), demo_note=sp.DEMO_NOTE,
                  left=max(0, int((pc.expires_at - datetime.now()).total_seconds())))


@app.get("/api/pay/code/{code}")
def pay_code_status(code: str, session: Session = Depends(get_session), user: User = Depends(current_user)):
    return sp.code_status(session, user, code)


@app.post("/wallet/coupon")
def wallet_coupon_create(store_id: int = Form(...), amount: str = Form(...), custom: str = Form(""),
                         session: Session = Depends(get_session), user: User = Depends(current_user)):
    store = session.get(Store, store_id)
    raw = custom if amount == "custom" else amount
    n = int("".join(ch for ch in raw if ch.isdigit()) or 0)
    if not store:
        raise HTTPException(404)
    try:
        c = sp.create_coupon(session, user, store, n)
    except sv.SisoError as e:
        return _back_pay(err=str(e), to="/wallet#coupons")
    return _back_pay(msg=f"{store.name} {c.amount:,}시소 쿠폰을 만들었어요. 가게에서 쿠폰을 열어 보여 주세요.",
                     to="/wallet#coupons")


@app.post("/wallet/coupon/{coupon_id}/{action}")
def wallet_coupon_action(coupon_id: int, action: str, session: Session = Depends(get_session),
                         user: User = Depends(current_user)):
    try:
        if action == "open":
            pc = sp.open_code(session, user, "coupon", coupon_id)
            return RedirectResponse(f"/pay/show/{pc.code}", status_code=303)
        if action == "cancel":
            sp.cancel_coupon(session, user, coupon_id)
            return _back_pay(msg="쿠폰을 취소했어요. 예약해 둔 시소가 다시 쓸 수 있게 됐어요.", to="/wallet#coupons")
    except sv.SisoError as e:
        return _back_pay(err=str(e), to="/wallet#coupons")
    raise HTTPException(400)


# ── 11. 사장님 카운터 (태블릿, 시연용 모의 결제) ───────────────────────
def _counter_url(store_id: int, tab: str = "order", **q) -> str:
    extra = "".join(f"&{k}={quote(str(v))}" for k, v in q.items() if v not in (None, ""))
    return f"/counter?store={store_id}&tab={tab}{extra}"


def _store_or_404(session: Session, store_id: int) -> Store:
    st = session.get(Store, store_id)
    if not st:
        raise HTTPException(404, "점포를 찾을 수 없어요.")
    return st


COUNTER_TABS = {"order": "테이블", "pay": "결제", "resv": "예약", "wait": "웨이팅"}


@app.get("/owner/counter", response_class=HTMLResponse, dependencies=[Depends(require_staff)], include_in_schema=False)
@app.get("/counter", response_class=HTMLResponse, dependencies=[Depends(require_staff)])
def counter(request: Request, store: int = 1, tab: str = "order", order: int = 0, paid: int = 0,
            table: str = "", msg: str = "", err: str = "", session: Session = Depends(get_session)):
    st = _store_or_404(session, store)
    tab = tab if tab in COUNTER_TABS else "order"
    now = datetime.now()
    orders = sp.counter_orders(session, st.id, now)
    open_orders = [o for o in orders if o.status in ("cooking", "served") and sp.order_due(o)]
    tables = sp.tables_for(st)
    orderable = table in tables
    for o in open_orders:
        if o.table_no != "직접 입력" and o.table_no not in tables:
            tables.append(o.table_no)
    table = table if table in tables else ""
    by_table = {t: [o for o in open_orders if o.table_no == t] for t in tables}
    dues = {t: sum(sp.order_due(o) for o in group) for t, group in by_table.items()}
    statuses = {t: "조리 중" if any(o.status == "cooking" for o in group) else "결제 대기" if group else "빈 테이블"
                for t, group in by_table.items()}
    resv = ua.store_reservations(session, st.id, now)
    cur = session.get(sp.CounterOrder, order) if order else None
    if cur and (cur.store_id != st.id or cur.status not in ("cooking", "served")):
        cur = None
    payments = sp.today_payments(session, st.id, now)
    paid_p = session.get(sp.Payment, paid) if paid else None
    if paid_p and paid_p.store_id != st.id:
        paid_p = None
    pay_orders = by_table[table] if table else [cur] if cur else []
    payment_tables = dict(session.exec(select(sp.CounterOrder.id, sp.CounterOrder.table_no).where(
        sp.CounterOrder.id.in_({p.order_id for p in payments if p.order_id})
    )).all())
    paid_r = session.get(Receipt, paid_p.receipt_id) if paid_p and paid_p.receipt_id else None
    users = {u.id: u.name for u in session.exec(select(User)).all()}
    return render(request, "counter.html", store=st, stores=session.exec(select(Store).order_by(Store.id)).all(),
                  tab=tab, tabs=COUNTER_TABS, menu=sp.menu_for(st), tables=tables, table=table,
                  orderable=orderable, table_orders=[o for o in orders if o.table_no == table],
                  table_dues=dues, table_statuses=statuses, occupied=sum(due > 0 for due in dues.values()),
                  pay_orders=pay_orders, due=sum(sp.order_due(o) for o in pay_orders), cur=cur,
                  direct_orders=[o for o in open_orders if o.table_no == "직접 입력"],
                  items_of=sp.order_items, payments=payments, payment_tables=payment_tables,
                  paid_p=paid_p, paid_r=paid_r, users=users,
                  resv=resv, seats_left=sp.seats_left(session, st, now, resv), waits=sp.waiting_list(session, st.id, now),
                  methods=sp.METHOD_LABELS, msg=msg, err=err, demo_note=sp.DEMO_NOTE, now=now,
                  secure=request.url.scheme == "https" or ops.is_local(request.client.host if request.client else None),
                  pay_sum=sum(p.amount for p in payments if p.status == "paid"),
                  siso_sum=sum(p.siso for p in payments if p.status == "paid"))


@app.post("/owner/counter/order", dependencies=[Depends(require_staff)], include_in_schema=False)
@app.post("/counter/order", dependencies=[Depends(require_staff)])
async def counter_order(request: Request, session: Session = Depends(get_session)):
    form = await request.form()
    session.execute(text("BEGIN IMMEDIATE"))
    st = _store_or_404(session, int(form.get("store", 0) or 0))
    menu = sp.menu_for(st)
    quantities = {item["id"]: str(form.get(f'q_{item["id"]}', "")) for item in menu}
    qty = {item_id: int(value) for item_id, value in quantities.items() if value.isdecimal() and len(value) <= 2}
    table = str(form.get("table_no", ""))
    try:
        o = sp.create_order(session, st, table, qty)
    except sv.SisoError as e:
        return RedirectResponse(_counter_url(st.id, "order", table=table, err=str(e)), status_code=303)
    return RedirectResponse(_counter_url(st.id, "order", table=table, msg=f"{o.table_no} 주문 {o.total:,}원 접수"),
                            status_code=303)


@app.post("/owner/counter/order/{order_id}/{status}", dependencies=[Depends(require_staff)], include_in_schema=False)
@app.post("/counter/order/{order_id}/{status}", dependencies=[Depends(require_staff)])
def counter_order_status(order_id: int, status: str, session: Session = Depends(get_session)):
    session.execute(text("BEGIN IMMEDIATE"))
    o = session.get(sp.CounterOrder, order_id)
    if (not o or o.status not in ("cooking", "served") or status not in ("cooking", "served", "cancelled")
            or (status == "cancelled" and o.paid)):
        raise HTTPException(400, "바꿀 수 없는 주문이에요.")
    o.status = status
    session.add(o)
    session.commit()
    return RedirectResponse(_counter_url(o.store_id, "order", table=o.table_no), status_code=303)


@app.post("/owner/counter/direct", dependencies=[Depends(require_staff)], include_in_schema=False)
@app.post("/counter/direct", dependencies=[Depends(require_staff)])
def counter_direct(store: int = Form(...), amount: str = Form(...), session: Session = Depends(get_session)):
    st = _store_or_404(session, store)
    amt = int("".join(ch for ch in amount if ch.isdigit()) or 0)
    if public.on() and amt > public.MAX_AMOUNT:
        return RedirectResponse(_counter_url(st.id, "pay", err=f"1건 {public.MAX_AMOUNT:,}원까지예요."),
                                status_code=303)
    try:
        o = sp.create_direct(session, st, amt)
    except sv.SisoError as e:
        return RedirectResponse(_counter_url(st.id, "pay", err=str(e)), status_code=303)
    return RedirectResponse(_counter_url(st.id, "pay", order=o.id), status_code=303)


# 카메라 진단: 카운터 스캐너가 켜질 때 카메라 이름·해상도·화면 크기·오류만 남긴다(영상·개인 정보 없음).
CAM_DIAG: deque = deque(maxlen=30)


def _short(v, n=80) -> str:
    return str(v)[:n]


@app.post("/counter/api/camdiag", include_in_schema=False)
async def counter_camdiag(request: Request):
    try:
        body = await request.json()
    except ValueError:
        return {"ok": False}
    if not isinstance(body, dict):
        return {"ok": False}
    ua = request.headers.get("user-agent", "")
    s = body.get("settings") if isinstance(body.get("settings"), dict) else {}
    row = dict(at=datetime.now().strftime("%H:%M:%S"), ip=request.client.host if request.client else "",
               app=" ".join(appver.app_in(ua) or ()), webview=" wv)" in ua or "; wv" in ua,
               android=_short(next(iter(re.findall(r"Android [0-9.]+[^;)]*;[^;)]*", ua)), ""), 60),
               cams=[_short(c, 60) for c in (body.get("cams") or [])[:8] if isinstance(c, str)],
               chosen=_short(body.get("chosen", ""), 60), settings={k: _short(v, 20) for k, v in list(s.items())[:5]},
               vw=int(body.get("vw") or 0), vh=int(body.get("vh") or 0), black=bool(body.get("black")),
               error=_short(body.get("error", ""), 120))
    CAM_DIAG.append(row)
    try:
        LOG_DIR = BASE.parent / "logs"
        LOG_DIR.mkdir(exist_ok=True)
        with open(LOG_DIR / "camdiag.log", "a", encoding="utf-8") as f:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    except OSError:
        pass
    return {"ok": True}


@app.get("/ops/appseen", dependencies=[Depends(require_staff)], include_in_schema=False)
def ops_appseen():
    """앱에서 온 최근 요청의 버전(새 앱 띠가 왜 뜨는지 확인용)."""
    return JSONResponse(dict(latest={a["key"]: a["version"] for a in inst.apps()}, seen=list(APP_SEEN)[::-1]))


@app.get("/ops/camdiag", dependencies=[Depends(require_staff)], include_in_schema=False)
def ops_camdiag():
    return JSONResponse(list(CAM_DIAG)[::-1])


@app.get("/owner/counter/api/preview", dependencies=[Depends(require_staff)], include_in_schema=False)
@app.get("/counter/api/preview", dependencies=[Depends(require_staff)])
def counter_preview(store: int, code: str, order: int = 0, table: str = "", due: int | None = None,
                    session: Session = Depends(get_session)):
    st = _store_or_404(session, store)
    try:
        group = sp.checkout_orders(session, st, order, table)
        return {"ok": True, **sp.preview(session, st, code, sp.checkout_due(group, due))}
    except sv.SisoError as e:
        return JSONResponse({"ok": False, "message": str(e)}, 400)


@app.post("/owner/counter/api/approve", dependencies=[Depends(require_staff)], include_in_schema=False)
@app.post("/counter/api/approve", dependencies=[Depends(require_staff)])
def counter_approve(store: int = Form(...), order: int = Form(0), code: str = Form(...),
                    table: str = Form(""), due: int | None = Form(None), session: Session = Depends(get_session)):
    session.execute(text("BEGIN IMMEDIATE"))
    st = _store_or_404(session, store)
    try:
        group = sp.checkout_orders(session, st, order, table)
        p = sp.approve_code(session, st, group[0], code, orders=group, expected_due=due)
    except sv.SisoError as e:
        return JSONResponse({"ok": False, "message": str(e)}, 400)
    return {"ok": True, "payment": p.id,
            "next": _counter_url(st.id, "pay", table=table, order=order if not table else None, paid=p.id)}


@app.post("/owner/counter/pay-other", dependencies=[Depends(require_staff)], include_in_schema=False)
@app.post("/counter/pay-other", dependencies=[Depends(require_staff)])
def counter_pay_other(store: int = Form(...), order: int = Form(0), method: str = Form(...), amount: str = Form(""),
                      table: str = Form(""), due: int | None = Form(None), session: Session = Depends(get_session)):
    session.execute(text("BEGIN IMMEDIATE"))
    st = _store_or_404(session, store)
    target = {"table": table, "order": order if not table else None}
    try:
        group = sp.checkout_orders(session, st, order, table)
        partial = int("".join(ch for ch in amount if ch.isdecimal()) or 0) or None
        p = sp.pay_other(session, st, group[0], method, partial, orders=group, expected_due=due)
    except sv.SisoError as e:
        return RedirectResponse(_counter_url(st.id, "pay", **target, err=str(e)), status_code=303)
    return RedirectResponse(_counter_url(st.id, "pay", **target, paid=p.id), status_code=303)


@app.post("/owner/counter/payment/{payment_id}/cancel", dependencies=[Depends(require_staff)], include_in_schema=False)
@app.post("/counter/payment/{payment_id}/cancel", dependencies=[Depends(require_staff)])
def counter_cancel(payment_id: int, store: int = Form(...), session: Session = Depends(get_session)):
    session.execute(text("BEGIN IMMEDIATE"))
    st = _store_or_404(session, store)
    try:
        p = sp.cancel_payment(session, st, payment_id)
    except sv.SisoError as e:
        return RedirectResponse(_counter_url(st.id, "pay", err=str(e)), status_code=303)
    return RedirectResponse(_counter_url(st.id, "pay", msg=f"결제 #{p.id} {p.amount:,}원을 취소했어요. "
                                                           "시소·카드 금액을 되돌렸어요."), status_code=303)


@app.post("/owner/counter/waiting", dependencies=[Depends(require_staff)], include_in_schema=False)
@app.post("/counter/waiting", dependencies=[Depends(require_staff)])
def counter_wait_add(store: int = Form(...), nickname: str = Form(...), party_size: int = Form(2),
                     session: Session = Depends(get_session)):
    st = _store_or_404(session, store)
    try:
        w = sp.add_waiting(session, st, nickname, party_size, datetime.now())
    except sv.SisoError as e:
        return RedirectResponse(_counter_url(st.id, "wait", err=str(e)), status_code=303)
    return RedirectResponse(_counter_url(st.id, "wait", msg=f"{w.number}번 {w.nickname} {w.party_size}명 등록"),
                            status_code=303)


@app.post("/owner/counter/waiting/{wid}/{status}", dependencies=[Depends(require_staff)], include_in_schema=False)
@app.post("/counter/waiting/{wid}/{status}", dependencies=[Depends(require_staff)])
def counter_wait_set(wid: int, status: str, store: int = Form(...), session: Session = Depends(get_session)):
    st = _store_or_404(session, store)
    try:
        sp.set_waiting(session, st, wid, status, datetime.now())
    except sv.SisoError as e:
        return RedirectResponse(_counter_url(st.id, "wait", err=str(e)), status_code=303)
    return RedirectResponse(_counter_url(st.id, "wait"), status_code=303)


@app.post("/owner/counter/resv/{rid}/{status}", dependencies=[Depends(require_staff)], include_in_schema=False)
@app.post("/counter/resv/{rid}/{status}", dependencies=[Depends(require_staff)])
def counter_resv_set(rid: int, status: str, store: int = Form(...), session: Session = Depends(get_session)):
    st = _store_or_404(session, store)
    try:
        sp.set_reservation(session, st, rid, status)
    except sv.SisoError as e:
        return RedirectResponse(_counter_url(st.id, "resv", err=str(e)), status_code=303)
    return RedirectResponse(_counter_url(st.id, "resv"), status_code=303)

