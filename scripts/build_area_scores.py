"""기획안 3-1 수치 재현: DDP 주변 23개 상권의 외식업 야간 매출과 점포당 야간 매출.

입력(서울 열린데이터광장 원본, data/raw):
  OA-15572 상권분석서비스(추정매출-상권) 2025년
  OA-15577 상권분석서비스(점포-상권) 2025년
  OA-15560 상권분석서비스(영역-상권) 좌표(상권 중심점)
출력: data/derived/area_scores_2025.csv, data/derived/area_summary_2025.txt
"""
from __future__ import annotations

import csv
import math
import struct
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "data" / "raw"
OUT = ROOT / "data" / "derived"
OUT.mkdir(parents=True, exist_ok=True)

SALES = RAW / "OA-15572" / "서울시 상권분석서비스(추정매출-상권)_2025년" / "서울시 상권분석서비스(추정매출-상권)_2025년.csv"
STORES = RAW / "OA-15577" / "서울시 상권분석서비스(점포-상권)_2025년" / "서울시 상권분석서비스(점포-상권)_2025년.csv"
AREA_DBF = RAW / "OA-15560" / "서울시 상권분석서비스(영역-상권)" / "서울시 상권분석서비스(영역-상권).dbf"

KEYWORDS = ["동대문", "종로5가", "을지로3가", "을지로4가", "창신", "신당", "황학", "광장"]
# 외식 행이 없는 3곳과 DDP에서 먼 5곳 제외(기획안 기준). 이름 일부로 맞춘다.
EXCLUDE = ["동대문상가A동", "동대문상가B동", "종로5가역 4번", "을지로입구역", "을지로2가", "동대문구청",
           "동대문경찰서", "동대문중앙새마을금고본점",
           "롯데백화점(시청광장"]  # '광장' 키워드로 잡히지만 시청 앞이라 DDP에서 멂
FOOD = {f"CS1000{i:02d}" for i in range(1, 11)}  # 외식 10업종
QUARTERS = {"20251", "20252", "20253", "20254"}
TOP_NAMES = ["을지로3가역", "동대문역사문화공원역", "동대문패션타운"]
BOTTOM10_DROP = ["창신역 1번", "동대문종합시장"]
PLAN = dict(total=3063e8, top3_share=60.4, bottom12_share=6.3, top3_per_store=13_887e4, mid8_per_store=11_149e4,
            bottom10_per_store=6_159e4)


def read_csv(path: Path):
    with open(path, encoding="cp949", newline="") as f:
        yield from csv.DictReader(f)


def read_dbf(path: Path) -> list[dict]:
    b = path.read_bytes()
    n, hlen, rlen = struct.unpack("<IHH", b[4:12])
    fields, pos = [], 32
    while b[pos] != 0x0D:
        name = b[pos:pos + 11].split(b"\0")[0].decode("ascii", "ignore")
        fields.append((name, b[pos + 16]))
        pos += 32
    rows = []
    for i in range(n):
        rec = b[hlen + i * rlen: hlen + (i + 1) * rlen]
        off, row = 1, {}
        for name, flen in fields:
            raw = rec[off:off + flen]
            try:
                row[name] = raw.decode("utf-8").strip()
            except UnicodeDecodeError:
                row[name] = raw.decode("cp949", "ignore").strip()
            off += flen
        rows.append(row)
    return rows


def tm_to_wgs84(x: float, y: float) -> tuple[float, float]:
    """Korea 2000 중부원점 TM(원점 38N 127E, 가산 200000/500000) → 위경도."""
    a, f = 6378137.0, 1 / 298.257222101
    e2 = 2 * f - f * f
    e4, e6 = e2 * e2, e2 ** 3
    lat0, lon0, fe, fn = math.radians(38), math.radians(127), 200000.0, 500000.0

    def m(p):
        return a * ((1 - e2 / 4 - 3 * e4 / 64 - 5 * e6 / 256) * p - (3 * e2 / 8 + 3 * e4 / 32 + 45 * e6 / 1024)
                    * math.sin(2 * p) + (15 * e4 / 256 + 45 * e6 / 1024) * math.sin(4 * p)
                    - (35 * e6 / 3072) * math.sin(6 * p))

    mm = m(lat0) + (y - fn)
    mu = mm / (a * (1 - e2 / 4 - 3 * e4 / 64 - 5 * e6 / 256))
    e1 = (1 - math.sqrt(1 - e2)) / (1 + math.sqrt(1 - e2))
    p1 = (mu + (3 * e1 / 2 - 27 * e1 ** 3 / 32) * math.sin(2 * mu) + (21 * e1 ** 2 / 16 - 55 * e1 ** 4 / 32)
          * math.sin(4 * mu) + (151 * e1 ** 3 / 96) * math.sin(6 * mu) + (1097 * e1 ** 4 / 512) * math.sin(8 * mu))
    ep2 = e2 / (1 - e2)
    c1, t1 = ep2 * math.cos(p1) ** 2, math.tan(p1) ** 2
    n1 = a / math.sqrt(1 - e2 * math.sin(p1) ** 2)
    r1 = a * (1 - e2) / (1 - e2 * math.sin(p1) ** 2) ** 1.5
    d = (x - fe) / n1
    lat = p1 - (n1 * math.tan(p1) / r1) * (d * d / 2 - (5 + 3 * t1 + 10 * c1 - 4 * c1 * c1 - 9 * ep2) * d ** 4 / 24
                                           + (61 + 90 * t1 + 298 * c1 + 45 * t1 * t1 - 252 * ep2 - 3 * c1 * c1)
                                           * d ** 6 / 720)
    lon = lon0 + (d - (1 + 2 * t1 + c1) * d ** 3 / 6 + (5 - 2 * c1 + 28 * t1 - 3 * c1 * c1 + 8 * ep2 + 24 * t1 * t1)
                  * d ** 5 / 120) / math.cos(p1)
    return math.degrees(lat), math.degrees(lon)


def main() -> None:
    sales = defaultdict(float)
    names: dict[str, str] = {}
    matched: dict[str, str] = {}
    for r in read_csv(SALES):
        nm = r["상권_코드_명"]
        if any(k in nm for k in KEYWORDS):
            matched[r["상권_코드"]] = nm
            if r["기준_년분기_코드"] in QUARTERS and r["서비스_업종_코드"] in FOOD:
                sales[r["상권_코드"]] += float(r["시간대_17~21_매출_금액"]) + float(r["시간대_21~24_매출_금액"])
                names[r["상권_코드"]] = nm
    excluded = {c: n for c, n in matched.items() if any(x in n for x in EXCLUDE)}
    target = {c: n for c, n in matched.items() if c not in excluded and c in names}
    no_food = {c: n for c, n in matched.items() if c not in names}

    stores = defaultdict(lambda: defaultdict(float))  # 상권 → 분기 → 점포 수
    similar = defaultdict(lambda: defaultdict(float))
    for r in read_csv(STORES):
        c = r["trdar_cd"] if "trdar_cd" in r else r["상권_코드"]
        q = r.get("stdr_yyqu_cd") or r.get("기준_년분기_코드")
        ind = r.get("svc_induty_cd") or r.get("서비스_업종_코드")
        if c in target and q in QUARTERS and ind in FOOD:
            stores[c][q] += float(r.get("stor_co") or r.get("점포_수") or 0)
            similar[c][q] += float(r.get("similr_induty_stor_co") or r.get("유사_업종_점포_수") or 0)

    centers = {}
    if AREA_DBF.exists():
        for row in read_dbf(AREA_DBF):
            code = row.get("TRDAR_CD") or row.get("trdar_cd")
            if code in target:
                try:
                    centers[code] = tm_to_wgs84(float(row["XCNTS_VALU"]), float(row["YDNTS_VALU"]))
                except (KeyError, ValueError):
                    pass

    rows = []
    for c, nm in target.items():
        avg_st = sum(stores[c].values()) / 4
        avg_sim = sum(similar[c].values()) / 4
        # 점포 수는 유사업종 점포 수(similr_induty_stor_co)의 4개 분기 평균. 기획안 수치가 이 기준으로 맞는다.
        per = sales[c] / avg_sim if avg_sim else 0
        rows.append(dict(trdar_cd=c, name=nm, night_sales_2025=round(sales[c]), avg_stores=round(avg_st, 2),
                         avg_similar_stores=round(avg_sim, 2), per_store_annual=round(per),
                         per_store_quarterly=round(per / 4),
                         lat=round(centers.get(c, (None, None))[0] or 0, 6) or "",
                         lng=round(centers.get(c, (None, None))[1] or 0, 6) or ""))
    vals = [r["per_store_quarterly"] for r in rows if r["avg_similar_stores"]]
    for r in rows:
        if r["avg_similar_stores"]:
            below = sum(1 for v in vals if v < r["per_store_quarterly"])
            pct = below / (len(vals) - 1) if len(vals) > 1 else 0.5
            r["percentile"], r["A"] = round(pct, 4), round(1 - pct, 4)
        else:
            r["percentile"] = r["A"] = ""
    rows.sort(key=lambda r: -r["night_sales_2025"])
    with open(OUT / "area_scores_2025.csv", "w", encoding="utf-8-sig", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))
        w.writeheader()
        w.writerows(rows)

    total = sum(r["night_sales_2025"] for r in rows)
    top3 = rows[:3]  # 매출 순 상위 3곳 = 을지로3가역·동대문역사문화공원역·동대문패션타운
    bottom12 = rows[-12:]
    mid8 = rows[3:11]
    bottom10 = [r for r in bottom12 if not any(x in r["name"] for x in BOTTOM10_DROP)]

    def pooled(g):
        st = sum(r["avg_similar_stores"] for r in g)
        return sum(r["night_sales_2025"] for r in g) / st if st else 0

    def mean(g):
        v = [r["per_store_annual"] for r in g if r["avg_similar_stores"]]
        return sum(v) / len(v) if v else 0

    lines = [
        f"키워드 일치 상권 {len(matched)}곳, 외식 행 없음 {len(no_food)}곳: {', '.join(no_food.values())}",
        f"제외 {len(excluded)}곳: {', '.join(excluded.values())}",
        f"대상 {len(rows)}곳",
        f"상위 3곳(매출 순): {', '.join(r['name'] for r in rows[:3])}",
        f"23곳 합: {total / 1e8:,.0f}억 원 (기획안 {PLAN['total'] / 1e8:,.0f}억)",
        f"상위 3곳 비중: {sum(r['night_sales_2025'] for r in top3) / total * 100:.1f}% (기획안 {PLAN['top3_share']}%)",
        f"하위 12곳 비중: {sum(r['night_sales_2025'] for r in bottom12) / total * 100:.1f}% (기획안 {PLAN['bottom12_share']}%)",
        f"점포당 연 야간 매출 상위 3곳: 합산 {pooled(top3) / 1e4:,.0f}만 / 평균 {mean(top3) / 1e4:,.0f}만 "
        f"(기획안 {PLAN['top3_per_store'] / 1e4:,.0f}만)",
        f"점포당 중간 8곳: 합산 {pooled(mid8) / 1e4:,.0f}만 / 평균 {mean(mid8) / 1e4:,.0f}만 "
        f"(기획안 {PLAN['mid8_per_store'] / 1e4:,.0f}만)",
        f"점포당 하위 10곳: 합산 {pooled(bottom10) / 1e4:,.0f}만 / 평균 {mean(bottom10) / 1e4:,.0f}만 "
        f"(기획안 {PLAN['bottom10_per_store'] / 1e4:,.0f}만)",
        f"좌표 확보 {len(centers)}곳",
    ]
    (OUT / "area_summary_2025.txt").write_text("\n".join(lines), encoding="utf-8")
    print("\n".join(lines))


if __name__ == "__main__":
    main()
