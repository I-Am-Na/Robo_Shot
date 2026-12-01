"""멀티모달 LLM 전달 전 이미지 리사이즈 및 Base64 data URL 변환 유틸리티."""

from __future__ import annotations

import base64
from io import BytesIO

from PIL import Image


def resize_image_bytes(
    image_bytes: bytes,
    max_width: int = 640,
    jpeg_quality: int = 80,
    bbox: tuple[int, int, int, int] | None = None,
    padding_ratio: float = 0.15,
) -> bytes:
    """필요 시 차량 bbox 영역(여백 포함)을 크롭한 뒤 가로 max_width 이하 JPEG 바이트로 변환한다."""
    with Image.open(BytesIO(image_bytes)) as img:
        rgb = img.convert("RGB")
        if bbox is not None:
            x1, y1, x2, y2 = bbox
            if x2 > x1 and y2 > y1:
                pad_x = round((x2 - x1) * padding_ratio)
                pad_y = round((y2 - y1) * padding_ratio)
                cx1 = max(0, x1 - pad_x)
                cy1 = max(0, y1 - pad_y)
                cx2 = min(rgb.width, x2 + pad_x)
                cy2 = min(rgb.height, y2 + pad_y)
                if cx2 > cx1 and cy2 > cy1:
                    rgb = rgb.crop((cx1, cy1, cx2, cy2))

        if max_width > 0 and rgb.width > max_width:
            ratio = max_width / float(rgb.width)
            new_height = max(1, round(rgb.height * ratio))
            rgb = rgb.resize((max_width, new_height), Image.Resampling.LANCZOS)

        buf = BytesIO()
        rgb.save(buf, format="JPEG", quality=jpeg_quality, optimize=True)
        return buf.getvalue()


def prepare_image_data_url(
    image_bytes: bytes,
    max_width: int = 640,
    jpeg_quality: int = 80,
    bbox: tuple[int, int, int, int] | None = None,
) -> str:
    """(선택적 크롭 +) 리사이즈된 JPEG 이미지를 OpenAI Vision용 data URL로 인코딩한다."""
    resized = resize_image_bytes(
        image_bytes,
        max_width=max_width,
        jpeg_quality=jpeg_quality,
        bbox=bbox,
    )
    encoded = base64.b64encode(resized).decode("ascii")
    return f"data:image/jpeg;base64,{encoded}"
