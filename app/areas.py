"""상권 통계 읽기(data/derived, scripts/build_area_layer.py·build_area_scores.py 결과)."""
from __future__ import annotations

import csv
from functools import lru_cache
from pathlib import Path

DERIVED = Path(__file__).resolve().parents[1] / "data" / "derived"
SLOTS = ["00~06", "06~11", "11~14", "14~17", "17~21", "21~24"]


@lru_cache(maxsize=1)
def ddp_areas() -> list[dict]:
    """DDP 주변 23개 상권(기획안 3-1)."""
    p = DERIVED / "area_scores_2025.csv"
    if not p.exists():
        return []
    rows = [r for r in csv.DictReader(p.open(encoding="utf-8-sig")) if r["avg_similar_stores"]]
    for r in rows:
        r["per_q"] = int(r["per_store_quarterly"])
    return sorted(rows, key=lambda r: -r["per_q"])


@lru_cache(maxsize=1)
def seoul_stats() -> dict[str, dict]:
    p = DERIVED / "area_stats_2025.csv"
    if not p.exists():
        return {}
    return {r["name"]: r for r in csv.DictReader(p.open(encoding="utf-8-sig"))}


def area_rank(name: str | None) -> dict | None:
    """점포당 야간 매출로 본 DDP 주변 상권 순위(1 = 가장 높음)."""
    rows = ddp_areas()
    for i, r in enumerate(rows):
        if r["name"] == name:
            return dict(rank=i + 1, n=len(rows), per_q=r["per_q"], name=name,
                        neighbors=rows[max(0, i - 2): i + 3])
    return None


def time_shares(name: str | None) -> list[dict]:
    r = seoul_stats().get(name or "")
    if not r:
        return []
    vals = [float(r[f"slot_{s}"]) for s in SLOTS]
    tot = sum(vals) or 1
    return [dict(slot=s, share=v / tot, night=s in ("17~21", "21~24")) for s, v in zip(SLOTS, vals)]
