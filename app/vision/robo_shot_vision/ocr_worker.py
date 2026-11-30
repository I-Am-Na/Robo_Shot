"""OCR 도우미 프로세스 — Paddle 환경(.venv-ocr)의 python 으로 실행된다. paddle_reader.PaddlePlateReader 가 띄운다.

YOLO(torch)와 Paddle 을 한 환경에 넣으면 CUDA 라이브러리가 충돌할 수 있어서 프로세스를 나눴다.

python -m robo_shot_vision.ocr_worker <모델 폴더>
입력(stdin) : 4바이트 길이(big-endian) + PNG 바이트
출력(stdout): 한 줄 JSON {"free": 자유 디코딩, "text": 형식 제약 결과, "score": 평균 log 확률}
"""

import json
import struct
import sys


def main() -> None:
    import cv2
    import numpy as np

    from robo_shot_vision.plate_ocr import Reader

    r = Reader(sys.argv[1])
    out = sys.stdout
    out.write(json.dumps({"ready": True}) + "\n"); out.flush()
    inp = sys.stdin.buffer
    while True:
        h = inp.read(4)
        if len(h) < 4:
            break
        n = struct.unpack(">I", h)[0]
        img = cv2.imdecode(np.frombuffer(inp.read(n), np.uint8), cv2.IMREAD_COLOR)
        try:
            free, (text, score) = r.read(img)
            out.write(json.dumps({"free": free, "text": text, "score": score}, ensure_ascii=False) + "\n")
        except Exception as e:  # 이미지 1장 실패로 도우미가 죽지 않게
            out.write(json.dumps({"error": str(e)}) + "\n")
        out.flush()


if __name__ == "__main__":
    main()
