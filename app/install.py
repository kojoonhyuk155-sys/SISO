"""휴대폰에 안드로이드 앱(APK)을 내려받게 하는 설치 페이지(/install) 도우미.

APK는 data/apk/ 에 둔다(scripts/copy_apks.py 로 SISO_Android\\apk 에서 복사). 공개 서버(Render)도 받게 git에 함께 올린다.
앱에 서버 주소를 고정하지 않고, 설치 뒤 '앱 열고 자동 설정' 딥링크(siso-<역할>://setup?server=호스트:포트)로 넘긴다.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path

from app.db import DATA_DIR

APK_DIR = DATA_DIR / "apk"

# 역할 → (앱 이름, 설명, 패키지). 순서가 페이지 카드 순서다.
FLAVORS: dict[str, tuple[str, str]] = {
    "customer": ("SISO", "손님용 앱이에요."),
    "owner": ("SISO 사장님", "가게 사장님 대시보드예요."),
    "counter": ("SISO 카운터", "가게 카운터 태블릿용이에요(가로 화면)."),
}

# 같은 서버의 http ↔ https 포트 짝. 시연(8000·8443)과 확인용(8002·8444).
HTTP_FOR_HTTPS = {8443: 8000, 8444: 8002}

_IPV4 = re.compile(r"^(25[0-5]|2[0-4]\d|1?\d?\d)(\.(25[0-5]|2[0-4]\d|1?\d?\d)){3}$")


def is_flavor(name: str) -> bool:
    return name in FLAVORS


def apk_path(flavor: str) -> Path | None:
    """data/apk/<역할>.apk. 정해진 역할 이름만 받으므로 경로 조작이 끼어들 틈이 없다."""
    if not is_flavor(flavor):
        return None
    p = APK_DIR / f"{flavor}.apk"
    return p if p.is_file() else None


def _versions() -> dict:
    try:
        return json.loads((APK_DIR / "versions.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def apps() -> list[dict]:
    meta = _versions()
    out = []
    for key, (name, desc) in FLAVORS.items():
        p = apk_path(key)
        out.append({
            "key": key, "name": name, "desc": desc, "ready": p is not None,
            "size_mb": round(p.stat().st_size / 1_048_576, 1) if p else 0,
            "version": str(meta.get(key, {}).get("version", "")),
        })
    return out


def download_name(flavor: str) -> str:
    ver = str(_versions().get(flavor, {}).get("version", "")).strip()
    return f"SISO-{flavor}-{ver}.apk" if re.fullmatch(r"[0-9][0-9A-Za-z.\-]*", ver) else f"SISO-{flavor}.apk"


def valid_server(value: str) -> str | None:
    """host:port 만 받는다. host는 IPv4 또는 localhost, 포트는 숫자(1~65535). 앱 쪽 검사와 같다."""
    host, sep, port = (value or "").strip().rpartition(":")
    if not sep or not port.isdigit() or not 0 < int(port) < 65536:
        return None
    host = host.lower()
    if host != "localhost" and not _IPV4.match(host):
        return None
    return f"{host}:{int(port)}"


def _pairs() -> dict[int, int]:
    """https→http 포트 짝. 다른 포트로 켤 때는 환경변수 SISO_HTTP_PORT·SISO_HTTPS_PORT 로 짝을 더한다."""
    pairs = dict(HTTP_FOR_HTTPS)
    h, s = os.getenv("SISO_HTTP_PORT", ""), os.getenv("SISO_HTTPS_PORT", "")
    if h.isdigit() and s.isdigit():
        pairs[int(s)] = int(h)
    return pairs


def https_port(request_port: int | None, scheme: str) -> int:
    if scheme == "https":
        return request_port or 8443
    return {v: k for k, v in _pairs().items()}.get(request_port or 8000, 8443)


def http_port(request_port: int | None, scheme: str) -> int:
    if scheme == "http":
        return request_port or 8000
    return _pairs().get(request_port or 8443, 8000)


def deep_link(flavor: str, server: str) -> str:
    return f"siso-{flavor}://setup?server={server}"


def is_ios(user_agent: str) -> bool:
    ua = user_agent or ""
    return any(k in ua for k in ("iPhone", "iPad", "iPod")) or ("Macintosh" in ua and "Mobile" in ua)
