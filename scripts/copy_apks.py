"""안드로이드 앱(APK)을 설치 페이지(/install)가 읽는 data/apk/ 로 복사한다.

    .\\.venv\\Scripts\\python.exe scripts\\copy_apks.py [SISO_Android\\apk 폴더]

폴더를 안 주면 이 프로젝트 옆의 SISO_Android\\apk 를 차례로 찾는다.
SISO-<역할>-<버전>.apk 중 버전이 가장 높은 것을 data/apk/<역할>.apk 로 두고, versions.json 에 버전·크기·SHA-256을 적는다.
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEST = ROOT / "data" / "apk"
ROLES = ("customer", "owner", "counter")
NAME = re.compile(r"^SISO-(customer|owner|counter)-(\d+(?:\.\d+)*)\.apk$")


def find_source() -> Path | None:
    desktop = Path.home() / "Desktop"
    for cand in (ROOT.parent / "SISO_Android" / "apk", ROOT.parent.parent / "SISO_Android" / "apk",
                 *desktop.glob("*/SISO_Android/apk")):
        if cand.is_dir():
            return cand
    return None


def main() -> int:
    src = Path(sys.argv[1]) if len(sys.argv) > 1 else find_source()
    if not src or not src.is_dir():
        print("SISO_Android\\apk 폴더를 찾지 못했어요. 경로를 인자로 주세요.")
        return 1
    best: dict[str, tuple[tuple[int, ...], str, Path]] = {}
    for p in src.iterdir():
        m = NAME.match(p.name)
        if m:
            ver = m.group(2)
            key = tuple(int(x) for x in ver.split("."))
            if m.group(1) not in best or key > best[m.group(1)][0]:
                best[m.group(1)] = (key, ver, p)
    if not best:
        print(f"{src} 에 SISO-<역할>-<버전>.apk 파일이 없어요.")
        return 1
    DEST.mkdir(parents=True, exist_ok=True)
    meta = {}
    for role in ROLES:
        if role not in best:
            print(f"- {role}: 없음")
            continue
        _, ver, p = best[role]
        out = DEST / f"{role}.apk"
        shutil.copyfile(p, out)
        meta[role] = {"version": ver, "size": out.stat().st_size,
                      "sha256": hashlib.sha256(out.read_bytes()).hexdigest()}
        print(f"- {role}: {p.name} → data/apk/{role}.apk ({out.stat().st_size:,} bytes)")
    (DEST / "versions.json").write_text(json.dumps(meta, ensure_ascii=False, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
