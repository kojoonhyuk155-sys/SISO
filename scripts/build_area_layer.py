"""서울 전체 상권 레이어: 상권 영역(OA-15560 SHP, TM→WGS84) + 2025 외식 10업종 매출.

출력(data/derived, 커밋 대상)
- areas_seoul.geojson : 상권 경계(단순화) + 점포당 분기 야간 매출·점포 수·A·5단계 등급
- area_stats_2025.csv : 상권별 야간 매출, 유사업종 점포 수(4개 분기 평균), 시간대별 매출(외식 10업종)

야간 = 17~24시(시간대_17~21 + 21~24). 점포당 값은 유사업종 점포 수로 나눈다(기획안 3-1과 같은 기준).
"""
from __future__ import annotations

import csv
import json
import struct
from collections import defaultdict
from pathlib import Path

from build_area_scores import AREA_DBF, FOOD, OUT, QUARTERS, SALES, STORES, read_csv, read_dbf, tm_to_wgs84

AREA_SHP = AREA_DBF.with_suffix(".shp")
SLOTS = ["00~06", "06~11", "11~14", "14~17", "17~21", "21~24"]
TOL_M = 4.0  # 경계 단순화 허용 오차(미터, TM 좌표 기준)


def read_shp_polygons(path: Path) -> list[list[list[tuple[float, float]]]]:
    b = path.read_bytes()
    pos, out = 100, []
    while pos < len(b):
        _, clen = struct.unpack(">ii", b[pos:pos + 8])
        rec = b[pos + 8: pos + 8 + clen * 2]
        pos += 8 + clen * 2
        stype = struct.unpack("<i", rec[:4])[0]
        if stype == 0:
            out.append([])
            continue
        nparts, npts = struct.unpack("<ii", rec[36:44])
        parts = list(struct.unpack(f"<{nparts}i", rec[44:44 + 4 * nparts])) + [npts]
        pts_off = 44 + 4 * nparts
        pts = [struct.unpack("<dd", rec[pts_off + 16 * i: pts_off + 16 * i + 16]) for i in range(npts)]
        out.append([pts[parts[i]:parts[i + 1]] for i in range(nparts)])
    return out


def simplify(pts: list[tuple[float, float]], tol: float) -> list[tuple[float, float]]:
    """Douglas–Peucker(반복형)."""
    if len(pts) < 5:
        return pts
    keep = [False] * len(pts)
    keep[0] = keep[-1] = True
    stack = [(0, len(pts) - 1)]
    while stack:
        i, j = stack.pop()
        (x1, y1), (x2, y2) = pts[i], pts[j]
        dx, dy = x2 - x1, y2 - y1
        norm = (dx * dx + dy * dy) ** 0.5 or 1e-9
        best, idx = 0.0, -1
        for k in range(i + 1, j):
            x, y = pts[k]
            d = abs(dy * x - dx * y + x2 * y1 - y2 * x1) / norm
            if d > best:
                best, idx = d, k
        if best > tol and idx > 0:
            keep[idx] = True
            stack += [(i, idx), (idx, j)]
    res = [p for p, k in zip(pts, keep) if k]
    return res if len(res) >= 4 else pts


def build_areas() -> int:
    night = defaultdict(float)
    slots = defaultdict(lambda: defaultdict(float))
    names, kinds = {}, {}
    for r in read_csv(SALES):
        if r["기준_년분기_코드"] not in QUARTERS or r["서비스_업종_코드"] not in FOOD:
            continue
        c = r["상권_코드"]
        names[c], kinds[c] = r["상권_코드_명"], r["상권_구분_코드_명"]
        for s in SLOTS:
            slots[c][s] += float(r[f"시간대_{s}_매출_금액"] or 0)
        night[c] += float(r["시간대_17~21_매출_금액"] or 0) + float(r["시간대_21~24_매출_금액"] or 0)

    similar = defaultdict(float)
    for r in read_csv(STORES):
        if r["stdr_yyqu_cd"] in QUARTERS and r["svc_induty_cd"] in FOOD:
            similar[r["trdar_cd"]] += float(r["similr_induty_stor_co"] or 0)

    stats = []
    for c, nm in names.items():
        sim = similar[c] / 4
        per_q = night[c] / sim / 4 if sim else 0
        total = sum(slots[c].values())
        stats.append(dict(trdar_cd=c, name=nm, kind=kinds[c], night_sales_2025=round(night[c]),
                          avg_similar_stores=round(sim, 2), per_store_quarterly=round(per_q),
                          **{f"slot_{s}": round(slots[c][s]) for s in SLOTS},
                          night_share=round(night[c] / total, 4) if total else 0))
    vals = sorted(s["per_store_quarterly"] for s in stats if s["avg_similar_stores"] >= 1)
    n = len(vals)
    cuts = [vals[int(n * q)] for q in (0.2, 0.4, 0.6, 0.8)]
    for s in stats:
        if s["avg_similar_stores"] >= 1:
            below = sum(1 for v in vals if v < s["per_store_quarterly"])
            pct = below / (n - 1)
            s["percentile"], s["A"] = round(pct, 4), round(1 - pct, 4)
            s["grade"] = sum(1 for c in cuts if s["per_store_quarterly"] >= c) + 1  # 1(낮음)~5(높음)
        else:
            s["percentile"] = s["A"] = ""
            s["grade"] = 0
    by_code = {s["trdar_cd"]: s for s in stats}

    with open(OUT / "area_stats_2025.csv", "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(stats[0].keys()))
        w.writeheader()
        w.writerows(sorted(stats, key=lambda s: s["trdar_cd"]))

    dbf = read_dbf(AREA_DBF)
    polys = read_shp_polygons(AREA_SHP)
    feats = []
    for row, rings in zip(dbf, polys):
        code = row.get("TRDAR_CD")
        s = by_code.get(code)
        if not rings:
            continue
        coords = []
        for ring in rings:
            ring = simplify(ring, TOL_M)
            coords.append([[round(lng, 5), round(lat, 5)] for lat, lng in (tm_to_wgs84(x, y) for x, y in ring)])
        try:
            clat, clng = tm_to_wgs84(float(row["XCNTS_VALU"]), float(row["YDNTS_VALU"]))
        except (KeyError, ValueError):
            clat, clng = coords[0][0][1], coords[0][0][0]
        props = dict(code=code, name=row.get("TRDAR_CD_N") or (s or {}).get("name", ""),
                     kind=(s or {}).get("kind") or row.get("TRDAR_SE_1", ""), gu=row.get("SIGNGU_CD_", ""),
                     lat=round(clat, 6), lng=round(clng, 6))
        if s:
            props.update(per_q=s["per_store_quarterly"], stores=s["avg_similar_stores"], night=s["night_sales_2025"],
                         A=s["A"], grade=s["grade"], night_share=s["night_share"])
        else:
            props.update(per_q=None, stores=0, night=0, A=None, grade=0, night_share=None)
        feats.append(dict(type="Feature", properties=props, geometry=dict(type="Polygon", coordinates=coords)))
    gj = dict(type="FeatureCollection", features=feats,
              meta=dict(source="서울시 상권분석서비스 영역(OA-15560)·추정매출 2025(OA-15572)·점포 2025(OA-15577)",
                        cuts=cuts, note="점포당 분기 야간(17~24시) 외식 매출, 유사업종 점포 수 기준"))
    (OUT / "areas_seoul.geojson").write_text(json.dumps(gj, ensure_ascii=False, separators=(",", ":")),
                                             encoding="utf-8")
    return len(feats)


if __name__ == "__main__":
    import sys
    sys.path.insert(0, str(Path(__file__).parent))
    print("상권", build_areas(), "곳")
