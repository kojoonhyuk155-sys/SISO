"""인쇄용 QR 2장 만들기: docs/print/관람QR.png, docs/print/앱접속QR.png (A4 비율, 150dpi).

  python scripts/make_print.py                         # 앱 주소는 지금 노트북 Wi-Fi IP의 https://IP:8443
  python scripts/make_print.py https://192.168.0.5:8443
"""
from __future__ import annotations

import sys
from pathlib import Path

import qrcode
from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parent))
from make_cert import local_ipv4  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "docs" / "print"
W, H = 1240, 1754
NAVY, BLUE, ORANGE = "#1E2A4A", "#3D5AD6", "#E8590C"
FONT_DIR = Path("C:/Windows/Fonts")


def font(size: int, bold: bool = False):
    for name in (["malgunbd.ttf"] if bold else []) + ["malgun.ttf"]:
        p = FONT_DIR / name
        if p.exists():
            return ImageFont.truetype(str(p), size)
    return ImageFont.load_default()


def center(draw, y, text, f, fill):
    w = draw.textlength(text, font=f)
    draw.text(((W - w) / 2, y), text, font=f, fill=fill)


def poster(path: Path, title: str, subtitle: str, data: str, lines: list[str], caption: str) -> None:
    img = Image.new("RGB", (W, H), "white")
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, W, 230], fill=NAVY)
    center(d, 60, "SISO", font(96, True), "white")
    d.rectangle([0, 230, W, 242], fill=ORANGE)
    center(d, 310, title, font(64, True), NAVY)
    center(d, 410, subtitle, font(36), BLUE)
    qr = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_M, box_size=20, border=2)
    qr.add_data(data)
    qr.make(fit=True)
    q = qr.make_image(fill_color=NAVY, back_color="white").convert("RGB").resize((820, 820), Image.NEAREST)
    img.paste(q, ((W - 820) // 2, 500))
    center(d, 1340, caption, font(34, True), NAVY)
    y = 1420
    for line in lines:
        center(d, y, line, font(32), "#4B5563")
        y += 52
    d.rectangle([0, H - 70, W, H], fill=NAVY)
    center(d, H - 58, "Syncore · 2026 서울 야간경제 활성화 해커톤 시연용", font(26), "white")
    path.parent.mkdir(parents=True, exist_ok=True)
    img.save(path, dpi=(150, 150))
    print(f"저장: {path.relative_to(ROOT)}")


def main() -> None:
    url = sys.argv[1] if len(sys.argv) > 1 else None
    if not url:
        ips = local_ipv4()
        url = f"https://{ips[0]}:8443" if ips else "https://localhost:8443"
    poster(OUT / "관람QR.png", "서울라이트 DDP 관람 인증", "SISO 앱 'QR 인증' 화면에서 스캔하세요",
           "SISO-DDP-SEOULLIGHT",
           ["인증하면 2시간 동안 행사장 1km 안 제휴점 페이백 +2%p", "2곳 이상 결제하면 1,000시소 추가"],
           "코드: SISO-DDP-SEOULLIGHT")
    poster(OUT / "앱접속QR.png", "SISO 체험하기", "휴대폰 카메라로 스캔해 접속하세요", url,
           ["노트북과 같은 와이파이(또는 핫스팟)에 먼저 연결해 주세요",
            "보안 경고가 나오면 안드로이드는 '고급 → 계속'",
            "아이폰은 '자세한 정보 보기 → 이 웹 사이트 방문'",
            "시연용 자체 인증서라 경고가 나와요. 개인정보는 받지 않아요"],
           url)


if __name__ == "__main__":
    main()
