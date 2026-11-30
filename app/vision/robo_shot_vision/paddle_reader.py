"""PlateReader 구현: 추가 학습 PP-OCRv5 + 형식 제약 (Paddle 환경의 도우미 프로세스로 실행).

read(crop) → (번호, 신뢰도 0~1). 신뢰도 = exp(형식 제약 경로의 평균 log 확률).
여러 프레임 투표·중복 방지는 Stabilizer 가 한다.
"""

import json
import math
import struct
import subprocess
from pathlib import Path
from typing import Any

PKG_ROOT = Path(__file__).resolve().parent.parent   # app/vision


class PaddlePlateReader:
    def __init__(self, model_dir: str, python: str):
        model = Path(model_dir)
        if not model.is_absolute():
            model = PKG_ROOT / model
        py = Path(python)
        if not py.is_absolute():
            py = PKG_ROOT / py
        if not (model / "inference.pdiparams").exists():
            raise SystemExit(f"OCR 모델이 없습니다: {model}")
        if not py.exists():
            raise SystemExit(f"OCR 환경 python 이 없습니다: {py}\n  → README 의 'OCR 환경 만들기'를 먼저 하세요.")
        self.p = subprocess.Popen([str(py), "-m", "robo_shot_vision.ocr_worker", str(model)], cwd=str(PKG_ROOT),
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
        while True:
            line = self.p.stdout.readline()
            if not line:
                raise SystemExit("OCR 도우미가 시작되지 않았어요 (Paddle 설치 확인).")
            if b"ready" in line:
                break

    def read(self, crop: Any) -> tuple[str, float]:
        import cv2

        if crop is None or getattr(crop, "size", 0) == 0:
            return "", 0.0
        ok, buf = cv2.imencode(".png", crop)
        if not ok:
            return "", 0.0
        self.p.stdin.write(struct.pack(">I", len(buf)) + buf.tobytes()); self.p.stdin.flush()
        res = json.loads(self.p.stdout.readline())
        if "text" not in res:
            return "", 0.0
        return res["text"], math.exp(res["score"])

    def close(self) -> None:
        if self.p.poll() is None:
            self.p.stdin.close()
            self.p.wait(timeout=5)
