"""영수증 OCR provider.

지금은 데모 모드만 있다. 실제 OCR(예: 클로바 OCR 영수증 모델)을 붙일 때는
OcrProvider 규약을 따르는 클래스를 만들고 get_ocr()에서 돌려주면 된다.
"""
from __future__ import annotations

import random
from dataclasses import dataclass
from datetime import datetime
from typing import Optional, Protocol


@dataclass
class OcrResult:
    amount: int
    approval_no: str
    paid_at: datetime
    note: str


class OcrProvider(Protocol):
    def extract(self, image_path: Optional[str]) -> OcrResult: ...


class DemoOcr:
    """사진을 실제로 읽지 않고 예시 값을 채운다. 사용자가 확인 화면에서 고친다."""

    def extract(self, image_path: Optional[str]) -> OcrResult:
        return OcrResult(
            amount=40_000,
            approval_no=f"{random.randint(0, 99_999_999):08d}",
            paid_at=datetime.now().replace(second=0, microsecond=0),
            note="데모 모드: 실제 인식 없이 예시 값을 채웠어요. 영수증과 다르면 고쳐 주세요.",
        )


def get_ocr() -> OcrProvider:
    return DemoOcr()
