"""화면 버전과 앱(APK) 버전 안내.

- 화면 버전: 서버를 켤 때 git에서 마지막 커밋 날짜·짧은 해시를 읽는다(예: 1218-14e64f6). git이 없으면
  Render가 넣어 주는 RENDER_GIT_COMMIT, 그것도 없으면 날짜만. 정적 CSS·JS 주소의 ?v= 에도 같은 값을 써서
  반영 뒤 앱을 새로고침하면 옛 캐시가 남지 않게 한다.
- 앱 버전: 안드로이드 앱은 User-Agent 끝에 'SISOApp/<버전> (<역할>)'을 붙인다(1.0·1.0.1은 'SISOApp/1.0').
  data/apk/versions.json의 최신 버전보다 낮으면 화면 위에 '새 앱이 있어요' 띠를 보여 준다.
"""
from __future__ import annotations

import os
import re
import subprocess
from datetime import datetime
from pathlib import Path

from app import install as inst

ROOT = Path(__file__).resolve().parent.parent
_UA = re.compile(r"SISOApp/([0-9][0-9.]*)\s*\((customer|owner|counter)\)")


def _read_git() -> str:
    try:
        out = subprocess.run(["git", "log", "-1", "--format=%cd-%h", "--date=format:%m%d"], cwd=ROOT,
                             capture_output=True, text=True, timeout=5)
        v = out.stdout.strip()
        if out.returncode == 0 and re.fullmatch(r"\d{4}-[0-9a-f]{4,12}", v):
            return v
    except (OSError, subprocess.SubprocessError):
        pass
    sha = os.getenv("RENDER_GIT_COMMIT", "").strip()[:7]
    day = datetime.now().strftime("%m%d")
    return f"{day}-{sha}" if re.fullmatch(r"[0-9a-f]{7}", sha) else day


SCREEN = _read_git()
STATIC_V = SCREEN.split("-")[-1]


def _tuple(v: str) -> tuple[int, ...]:
    return tuple(int(x) for x in re.findall(r"\d+", v)[:4])


def app_in(user_agent: str) -> tuple[str, str] | None:
    """(버전, 역할) 또는 None(앱 밖)."""
    m = _UA.search(user_agent or "")
    return (m.group(1), m.group(2)) if m else None


def app_update(request) -> dict | None:
    """이 요청이 앱에서 왔고, 설치 화면에 더 새 APK가 있으면 {'have', 'latest', 'role'}."""
    got = app_in(request.headers.get("user-agent", ""))
    if not got:
        return None
    have, role = got
    latest = next((a["version"] for a in inst.apps() if a["key"] == role and a["ready"]), "")
    if latest and _tuple(latest) > _tuple(have):
        return dict(have=have, latest=latest, role=role)
    return None
