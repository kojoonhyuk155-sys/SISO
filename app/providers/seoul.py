"""서울 열린데이터광장 실시간 API: 따릉이, 지하철 도착, 문화행사.

- 화면 요청을 막지 않도록, 캐시가 오래되면 백그라운드에서 새로 받고 지금은 가진 값을 돌려준다.
- 메모리에 값이 없으면 data/realtime의 마지막 저장 파일을 쓴다(API 실패·키 없음 대비).
- 캐시: 따릉이 1분, 지하철 30초, 문화행사 하루.
- 인증키 값은 출력하지 않는다.
"""
from __future__ import annotations

import glob
import json
import math
import os
import threading
import time
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

import httpx

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "data" / "realtime"
DDP = (37.5671, 127.0095)
SUBWAY_STATION = "동대문역사문화공원"
SUBWAY_POS = (37.56565, 127.00785)
BIKE_RADIUS_M = 1000
LINE_NAMES = {"1001": "1호선", "1002": "2호선", "1003": "3호선", "1004": "4호선", "1005": "5호선",
              "1006": "6호선", "1007": "7호선", "1008": "8호선", "1009": "9호선"}


def dist_m(lat1, lng1, lat2, lng2) -> float:
    r = 6_371_000
    p1, p2 = math.radians(lat1), math.radians(lat2)
    a = (math.sin((p2 - p1) / 2) ** 2
         + math.cos(p1) * math.cos(p2) * math.sin(math.radians(lng2 - lng1) / 2) ** 2)
    return 2 * r * math.asin(math.sqrt(a))


def _get(url: str, timeout: float = 15):
    r = httpx.get(url, timeout=timeout)
    r.raise_for_status()
    return r.json()


def save(name: str, data) -> Path:
    OUT.mkdir(parents=True, exist_ok=True)
    p = OUT / f"{name}_{datetime.now():%Y%m%d_%H%M%S}.json"
    p.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    return p


# ── 수집 함수(키 필요) ─────────────────────────────────────
def fetch_bikes(key: str) -> list[dict]:
    rows = []
    for start in range(1, 5001, 1000):
        part = _get(f"http://openapi.seoul.go.kr:8088/{key}/json/bikeList/{start}/{start + 999}/") \
            .get("rentBikeStatus", {}).get("row", [])
        rows += part
        if len(part) < 1000:
            break
    near = []
    for r in rows:
        try:
            lat, lng = float(r["stationLatitude"]), float(r["stationLongitude"])
        except (KeyError, ValueError):
            continue
        d = dist_m(DDP[0], DDP[1], lat, lng)
        if d <= BIKE_RADIUS_M:
            name = r.get("stationName", "")
            near.append(dict(name=name.split(".", 1)[-1].strip() if "." in name else name, lat=lat, lng=lng,
                             bikes=int(r.get("parkingBikeTotCnt", 0)), racks=int(r.get("rackTotCnt", 0)),
                             dist_m=round(d)))
    near.sort(key=lambda x: x["dist_m"])
    return near


def fetch_subway(key: str) -> list[dict]:
    data = _get(f"http://swopenAPI.seoul.go.kr/api/subway/{key}/json/realtimeStationArrival/0/30/"
                f"{quote(SUBWAY_STATION)}", timeout=10)
    out = []
    for r in data.get("realtimeArrivalList", []) or []:
        out.append(dict(line=LINE_NAMES.get(r.get("subwayId", ""), r.get("subwayId", "")),
                        direction=r.get("updnLine", ""), heading=r.get("trainLineNm", ""),
                        msg=r.get("arvlMsg2", ""), seconds=int(r.get("barvlDt", 0) or 0),
                        received=r.get("recptnDt", "")))
    out.sort(key=lambda x: (x["line"], x["direction"], x["seconds"]))
    return out


def _web(url: str) -> str:
    """API에 들어 있는 http(s) 주소만 쓴다(그 밖의 형식은 버린다)."""
    url = (url or "").strip()
    return url if url.startswith(("https://", "http://")) and " " not in url and len(url) < 1000 else ""


def event_row(r: dict) -> dict:
    """문화행사(OA-15486) 원본 행 → 화면용. 포스터는 원본 주소를 그대로 쓴다(저장·재배포하지 않음)."""
    return dict(title=r.get("TITLE", ""), start=r.get("STRTDATE", "")[:10], end=r.get("END_DATE", "")[:10],
                place=r.get("PLACE", ""), kind=r.get("CODENAME", ""), fee=r.get("USE_FEE", ""),
                target=r.get("USE_TRGT", ""), org=r.get("ORG_NAME", ""), time=r.get("PRO_TIME", ""),
                free=r.get("IS_FREE", ""), poster=_web(r.get("MAIN_IMG", "")),
                org_link=_web(r.get("ORG_LINK", "")), portal=_web(r.get("HMPG_ADDR", "")),
                link=_web(r.get("HMPG_ADDR") or r.get("ORG_LINK", "")))


def fetch_events(key: str) -> dict:
    rows, total, start = [], None, 1
    while total is None or start <= total:
        info = _get(f"http://openapi.seoul.go.kr:8088/{key}/json/culturalEventInfo/{start}/{start + 999}/") \
            .get("culturalEventInfo", {})
        total = int(info.get("list_total_count", 0))
        part = info.get("row", [])
        if not part:
            break
        rows += part
        start += 1000
    today = datetime.now().strftime("%Y-%m-%d")
    ddp = [r for r in rows if any(k in (r.get("PLACE", "") + r.get("TITLE", "")) for k in ("DDP", "동대문디자인플라자"))]
    cur = [event_row(r) for r in ddp if r.get("END_DATE", "")[:10] >= today]
    cur.sort(key=lambda x: (x["start"], x["end"]))
    return dict(total=len(rows), ddp_total=len(ddp), events=cur)


# ── 캐시 ──────────────────────────────────────────────────
class LiveCache:
    def __init__(self, name: str, ttl: float, env: str, fetcher, file_prefix: str, convert=None,
                 fallback_glob: str | None = None):
        self.name, self.ttl, self.env, self.fetcher = name, ttl, env, fetcher
        self.file_prefix, self.convert, self.fallback_glob = file_prefix, convert, fallback_glob
        self.value, self.at, self.source = None, 0.0, ""
        self._lock = threading.Lock()
        self._busy = False

    def _key(self) -> str:
        return os.getenv(self.env, "").strip()

    def _load_file(self) -> bool:
        files = sorted(glob.glob(str(OUT / f"{self.file_prefix}_*.json")))
        if not files and self.fallback_glob:
            files = sorted(glob.glob(str(OUT / self.fallback_glob)))
        if not files:
            return False
        try:
            data = json.loads(Path(files[-1]).read_text(encoding="utf-8"))
            if self.convert:
                data = self.convert(data)
        except (ValueError, KeyError, TypeError):
            return False
        self.value, self.at, self.source = data, os.path.getmtime(files[-1]), "마지막 저장값"
        return True

    def _refresh(self) -> None:
        try:
            data = self.fetcher(self._key())
            save(self.file_prefix, data)
            with self._lock:
                self.value, self.at, self.source = data, time.time(), "실시간"
        except Exception:  # 실패하면 가진 값을 계속 쓴다
            with self._lock:
                if self.value is not None and self.source == "실시간":
                    self.source = "마지막 수신값(갱신 실패)"
        finally:
            self._busy = False

    def get(self) -> tuple[object, datetime | None, str]:
        with self._lock:
            if self.value is None:
                self._load_file()
            stale = time.time() - self.at > self.ttl
            start = stale and self._key() and not self._busy
            if start:
                self._busy = True
        if start:
            if self.value is None:  # 처음이고 저장 파일도 없으면 한 번은 기다린다
                self._refresh()
            else:
                threading.Thread(target=self._refresh, daemon=True).start()
        if self.value is None:
            return None, None, "자료 없음(인증키 필요)"
        return self.value, datetime.fromtimestamp(self.at), self.source


def _events_from_file(data):
    # scripts/fetch_realtime.py가 예전 형식(원본 행 목록)으로 저장한 파일도 읽는다
    if isinstance(data, dict):
        return data
    today = datetime.now().strftime("%Y-%m-%d")
    cur = [event_row(r) for r in data if r.get("END_DATE", "")[:10] >= today]
    return dict(total=None, ddp_total=None, events=sorted(cur, key=lambda x: (x["start"], x["end"])))


bikes = LiveCache("따릉이", 60, "SEOUL_API_KEY", fetch_bikes, "live_bikes")
subway = LiveCache("지하철", 30, "SEOUL_SUBWAY_API_KEY", fetch_subway, "live_subway")
events = LiveCache("문화행사", 24 * 3600, "SEOUL_API_KEY", fetch_events, "live_events", _events_from_file,
                   fallback_glob="events_ddp_2*.json")


_detail_cache: dict = {}


def event_details() -> dict[str, dict]:
    """행사명 → 포스터·공지 주소. 내려받아 둔 원본 파일(events_ddp*_*.json)과 지금 캐시에서 모은다."""
    files = sorted(glob.glob(str(OUT / "events_ddp*_*.json")))
    sig = tuple((f, os.path.getmtime(f)) for f in files)
    if _detail_cache.get("sig") != sig:
        idx = {}
        for f in files:
            try:
                rows = json.loads(Path(f).read_text(encoding="utf-8"))
            except (ValueError, OSError):
                continue
            if isinstance(rows, list):
                for r in rows:
                    if isinstance(r, dict) and r.get("TITLE"):
                        idx[r["TITLE"]] = event_row(r)
        _detail_cache.update(sig=sig, idx=idx)
    idx = dict(_detail_cache["idx"])
    data, _, _ = events.get()
    for e in (data or {}).get("events", []) if isinstance(data, dict) else []:
        if e.get("poster") or e.get("org_link"):
            idx[e["title"]] = e
    return idx


def with_details(rows: list[dict]) -> list[dict]:
    """목록 행에 포스터·공지·문화포털 주소를 채운다(행사명으로 맞춤). 없으면 빈 값."""
    idx = event_details()
    out = []
    for e in rows:
        d = idx.get(e.get("title", ""), {})
        merged = dict(d, **{k: v for k, v in e.items() if v not in (None, "")})
        for k in ("poster", "org_link", "portal"):
            merged[k] = _web(merged.get(k, ""))
        if not merged.get("portal") and "culture.seoul.go.kr" in (merged.get("link") or ""):
            merged["portal"] = _web(merged["link"])
        if not merged.get("org_link") and merged.get("link") and merged.get("link") != merged.get("portal"):
            merged["org_link"] = _web(merged["link"])
        out.append(merged)
    return out


def nearest_bikes(lat: float, lng: float, n: int = 3) -> list[dict]:
    data, _, _ = bikes.get()
    rows = [dict(b, d=round(dist_m(lat, lng, b["lat"], b["lng"]))) for b in (data or [])]
    return sorted(rows, key=lambda b: b["d"])[:n]


def next_trains(per_direction: int = 1) -> list[dict]:
    """노선·방향별 가장 빠른 열차."""
    data, _, _ = subway.get()
    seen, out = {}, []
    for t in data or []:
        k = (t["line"], t["direction"])
        if seen.get(k, 0) < per_direction:
            seen[k] = seen.get(k, 0) + 1
            out.append(t)
    return out
