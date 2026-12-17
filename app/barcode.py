"""Code128(C) 바코드를 SVG로 그린다. 외부 라이브러리·CDN 없이 서버에서 만든다(숫자 짝수 자리 전용)."""
from __future__ import annotations

# 값 0~106의 막대·공백 폭(모듈 수). 106은 정지 기호(7개 폭).
PATTERNS = (
    "212222", "222122", "222221", "121223", "121322", "131222", "122213", "122312", "132212", "221213",
    "221312", "231212", "112232", "122132", "122231", "113222", "123122", "123221", "223211", "221132",
    "221231", "213212", "223112", "312131", "311222", "321122", "321221", "312212", "322112", "322211",
    "212123", "212321", "232121", "111323", "131123", "131321", "112313", "132113", "132311", "211313",
    "231113", "231311", "112133", "112331", "132131", "113123", "113321", "133121", "313121", "211331",
    "231131", "213113", "213311", "213131", "311123", "311321", "331121", "312113", "312311", "332111",
    "314111", "221411", "431111", "111224", "111422", "121124", "121421", "141122", "141221", "112214",
    "112412", "122114", "122411", "142112", "142211", "241211", "221114", "413111", "241112", "134111",
    "111242", "121142", "121241", "114212", "124112", "124211", "411212", "421112", "421211", "212141",
    "214121", "412121", "111143", "111341", "131141", "114113", "114311", "411113", "411311", "113141",
    "114131", "311141", "411131", "211412", "211214", "211232", "2331112",
)
START_C, STOP = 105, 106


def code128c_values(digits: str) -> list[int]:
    if not digits.isdigit() or len(digits) % 2:
        raise ValueError("Code128-C는 숫자 짝수 자리만 그려요.")
    vals = [START_C] + [int(digits[i:i + 2]) for i in range(0, len(digits), 2)]
    check = (vals[0] + sum(v * i for i, v in enumerate(vals[1:], start=1))) % 103
    return vals + [check, STOP]


def code128_svg(digits: str, module: int = 3, height: int = 90, quiet: int = 10) -> str:
    """흰 배경 위 검은 막대 SVG. module = 가장 가는 막대 폭(px)."""
    widths = "".join(PATTERNS[v] for v in code128c_values(digits))
    x = quiet * module
    rects = []
    for i, w in enumerate(widths):
        w = int(w) * module
        if i % 2 == 0:  # 짝수 번째가 막대, 홀수 번째가 공백
            rects.append(f'<rect x="{x}" y="0" width="{w}" height="{height}"/>')
        x += w
    total = x + quiet * module
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {total} {height}" width="100%" '
            f'preserveAspectRatio="none" role="img" aria-label="결제 바코드 {digits}" class="barcode">'
            f'<rect width="{total}" height="{height}" fill="#fff"/><g fill="#000">{"".join(rects)}</g></svg>')
