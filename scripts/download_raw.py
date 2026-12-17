"""서울 열린데이터광장 파일 내려받기.

사용법:
  python scripts/download_raw.py list OA-15572            # 파일 목록 보기
  python scripts/download_raw.py get OA-15572 "2025년"     # 파일명에 '2025년'이 든 파일 받기
원본 그대로 data/raw/<데이터셋ID>/ 에 저장한다.
"""
from __future__ import annotations

import html
import re
import sys
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
RAW = ROOT / "data" / "raw"
PAGE = "https://data.seoul.go.kr/dataList/{id}/S/1/datasetView.do"
DOWN = "https://datafile.seoul.go.kr/bigfile/iot/inf/nio_download.do?&useCache=false"
UA = {"User-Agent": "Mozilla/5.0 (data download script)"}


def list_files(inf_id: str) -> tuple[list[dict], str]:
    page = PAGE.format(id=inf_id)
    c = httpx.get(page, headers=UA, timeout=30, follow_redirects=True).text
    m = re.search(r'name="frmFile".*?name="infSeq" value="(\d+)"', c, re.S)
    inf_seq = m.group(1) if m else "1"
    rows = []
    for tr in re.findall(r'<tr id="fileTr_\d+">(.*?)</tr>', c, re.S):
        t = re.search(r'<span title="([^"]+)" onclick="javascript:downloadFile\(\'(\d+)\'\)', tr)
        tds = [re.sub(r"<[^>]+>", "", x).strip() for x in re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)]
        if t:
            rows.append(dict(name=html.unescape(t.group(1)), seq=t.group(2), size_mb=tds[3] if len(tds) > 3 else "",
                             updated=tds[4] if len(tds) > 4 else ""))
    return rows, inf_seq


def download(inf_id: str, row: dict, inf_seq: str) -> Path:
    out_dir = RAW / inf_id
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / row["name"]
    data = {"infId": inf_id, "seqNo": "", "seq": row["seq"], "infSeq": inf_seq}
    with httpx.stream("POST", DOWN, data=data, headers=UA | {"Referer": PAGE.format(id=inf_id)},
                      timeout=600, follow_redirects=True) as r:
        r.raise_for_status()
        with open(out, "wb") as f:
            for chunk in r.iter_bytes(1 << 20):
                f.write(chunk)
    return out


def download_sheet(inf_id: str, out_name: str) -> Path:
    """시트형 데이터셋 전체를 CSV로 받는다(페이지의 'CSV 내려받기'와 같은 요청)."""
    page = PAGE.format(id=inf_id)
    c = httpx.get(page, headers=UA, timeout=30, follow_redirects=True).text

    def val(name, default=""):
        m = re.search(rf'(?:id|name)="{name}"[^>]*value="([^"]*)"', c)
        return html.unescape(m.group(1)) if m else default

    data = {"srvType": "S", "infId": inf_id, "serviceKind": "1", "pageNo": "1",
            "gridTotalCnt": val("gridTotalCnt", "0"), "ssUserId": "SAMPLE_VIEW", "strWhere": "",
            "strOrderby": val("strOrderby"), "filterCol": "필터선택", "txtFilter": ""}
    out_dir = RAW / inf_id
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / out_name
    r = httpx.post("https://datafile.seoul.go.kr/bigfile/iot/sheet/csv/download.do", data=data,
                   headers=UA | {"Referer": page}, timeout=600, follow_redirects=True)
    r.raise_for_status()
    out.write_bytes(r.content)
    print(f"rows(grid)={data['gridTotalCnt']} orderby={data['strOrderby']!r}")
    return out


if __name__ == "__main__":
    cmd, inf_id = sys.argv[1], sys.argv[2]
    if cmd == "sheet":
        p = download_sheet(inf_id, sys.argv[3])
        print(f"saved {p.relative_to(ROOT)}  {p.stat().st_size / 1e6:.2f} MB")
        sys.exit(0)
    rows, inf_seq = list_files(inf_id)
    if cmd == "list":
        for r in rows:
            print(f"{r['seq']:>4}  {r['size_mb']:>8} MB  {r['updated']}  {r['name']}")
    else:
        pats = sys.argv[3:]
        for r in rows:
            if not pats or any(p in r["name"] for p in pats):
                p = download(inf_id, r, inf_seq)
                print(f"saved {p.relative_to(ROOT)}  {p.stat().st_size / 1e6:.2f} MB")
