"""모델 갈아끼우는 자리. 학습된 모델은 이 두 인터페이스만 맞추면 된다."""

from dataclasses import dataclass
from typing import Any, Protocol

from robo_shot_vision.geometry import BBox


@dataclass
class PlateDetection:
    """프레임에서 찾은 번호판 1개."""

    plate_bbox: BBox
    confidence: float
    crop: Any  # 번호판 부분 이미지 (numpy 배열)
    vehicle_bbox: BBox | None = None  # 번호판이 속한 차량 박스 (있으면 라인 판단에 사용)
    vehicle_class: str | None = None  # 차량 종류 (2단계 검출일 때, 예: ambulance)


@dataclass
class FrameDetections:
    """프레임 1장의 검출 결과.

    vehicles: 번호판이 안 보이는 차량까지 포함한 모든 차량 박스.
              번호판이 가려진 차를 '나갔다'로 잘못 보지 않게 차량 추적에 쓴다.
    """

    plates: list[PlateDetection]
    vehicles: list[BBox]


class PlateDetector(Protocol):
    def detect(self, frame: Any) -> "FrameDetections | list[PlateDetection]":
        """번호판만 학습한 모델은 list[PlateDetection]만 돌려줘도 된다 (차량 추적 없이 동작)."""
        ...


class PlateReader(Protocol):
    def read(self, crop: Any) -> tuple[str, float]:
        """번호판 이미지 → (문자열, 신뢰도 0~1)"""
        ...
