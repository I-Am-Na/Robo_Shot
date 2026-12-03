"""주유 라인 구역(테이프 바깥 사각형) 손으로 찍기 → config.json 의 cm_lines outer 저장.

env -u PYTHONPATH .venv/bin/python -m robo_shot_vision.pick_zones                       (config 의 source 카메라)
env -u PYTHONPATH .venv/bin/python -m robo_shot_vision.pick_zones --source sample.jpg   (사진/영상 파일)

좌표 기준: 웹캠·사진은 실행할 때와 같은 1280x720 이어야 합니다 (다르면 저장하지 않음).
영상 파일은 그 영상의 해상도 그대로 찍습니다 (실행할 때도 같은 영상을 쓰는 경우).

라인마다 테이프 바깥 모서리 4점을 찍습니다: 뒤-왼 → 뒤-오 → 앞-오 → 앞-왼 (= 화면 왼쪽위 → 오른쪽위 → 오른쪽아래 → 왼쪽아래).
config 의 cm_lines 순서(line_num 작은 것부터)대로 찍습니다.

조작
  마우스 왼쪽 클릭 : 점 추가
  r               : 마지막 점 지우기
  Enter / Space   : 저장 (모든 라인을 다 찍었을 때) → config.json 의 outer 를 바꾸고 auto_zones 를 false 로
  q / ESC         : 저장하지 않고 끝

저장하면 auto_zones 가 false 가 되어, 실행할 때 자동 찾기 대신 찍은 좌표를 그대로 씁니다.
자동 찾기로 돌아가려면 config.json 에서 "auto_zones": true 로 바꾸세요.
"""

import argparse
import json
import os
import tempfile
from pathlib import Path

RUN_SIZE = (1280, 720)   # 웹캠 실행 해상도 (__main__.py 와 같음)
IMAGE_EXT = (".jpg", ".jpeg", ".png", ".bmp")
CORNERS = ["back-left", "back-right", "front-right", "front-left"]


def grab_frame(source):
    """config/인자의 source 에서 한 장 가져오기 (웹캠은 실행할 때와 같은 1280x720 MJPG)."""
    import cv2

    if isinstance(source, str) and Path(source).suffix.lower() in IMAGE_EXT:
        img = cv2.imread(source)
        if img is None:
            raise SystemExit(f"사진을 열 수 없습니다: {source}")
        return img
    webcam = isinstance(source, int) or str(source).startswith("/dev/video")
    cap = cv2.VideoCapture(source, cv2.CAP_V4L2) if webcam else cv2.VideoCapture(source)
    if webcam:
        cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*"MJPG"))
        cap.set(cv2.CAP_PROP_FRAME_WIDTH, 1280)
        cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 720)
        for _ in range(15):          # 노출이 안정될 때까지 몇 장 버림
            cap.read()
    ok, frame = cap.read()
    cap.release()
    if not ok:
        raise SystemExit(f"영상을 열 수 없습니다: {source}")
    return frame


def check_size(source, frame) -> None:
    """찍는 화면과 실행 화면의 좌표 기준이 같은지 확인. 웹캠·사진은 1280x720 이어야 함 (영상 파일은 그 영상 기준)."""
    h, w = frame.shape[:2]
    video_file = isinstance(source, str) and not source.startswith("/dev/video") and Path(source).suffix.lower() not in IMAGE_EXT
    if video_file:
        print(f"영상 파일 해상도 {w}x{h} 기준으로 찍습니다 (실행할 때도 같은 영상을 써야 맞습니다).")
        return
    if (w, h) != RUN_SIZE:
        raise SystemExit(f"화면이 {w}x{h} 입니다. 실행 좌표 기준 {RUN_SIZE[0]}x{RUN_SIZE[1]} 와 달라 저장하면 구역이 어긋납니다.\n"
                         f"  → 웹캠이 1280x720 을 지원하는지, 사진이면 원본(1280x720) 캡처를 쓰세요.")


def save_zones(config_path: Path, quads: list, keep_auto: bool = False) -> dict:
    """config.json 의 cm_lines(line_num 순서)에 outer 를 넣고 저장. 다른 설정은 그대로 둔다.

    저장 전에 새 좌표로 라인을 만들어 보고(겹친 점·한 줄 위의 점 거부), 임시 파일에 다 쓴 뒤 바꿔 넣는다
    → 실패하면 기존 config.json 은 그대로 남는다.
    """
    from robo_shot_vision.config import _cm_line

    raw = json.loads(config_path.read_text(encoding="utf-8"))
    lines = sorted(raw["cm_lines"], key=lambda z: z["line_num"])
    if len(quads) != len(lines):
        raise ValueError(f"라인 {len(lines)}개인데 사각형 {len(quads)}개를 찍었습니다.")
    for z, q in zip(lines, quads):
        if len(q) != 4:
            raise ValueError(f"{z['line_num']}번 라인은 4점이어야 합니다: {q}")
        z["outer"] = [[int(x), int(y)] for x, y in q]
        try:
            _cm_line(z)                  # 실행할 때와 같은 검사 (사각형이 아니면 ValueError)
        except (ValueError, ZeroDivisionError) as e:
            raise ValueError(f"{z['line_num']}번 라인 좌표가 사각형이 아닙니다 (같은 점을 두 번 찍었거나 세 점이 한 줄): {e}") from e
    if not keep_auto:
        raw["auto_zones"] = False
    fd, tmp = tempfile.mkstemp(dir=config_path.parent, prefix=".config.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(json.dumps(raw, ensure_ascii=False, indent=2) + "\n")
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, config_path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    return raw


def main() -> None:
    import cv2
    import numpy as np

    from robo_shot_vision.config import load_config

    parser = argparse.ArgumentParser(description="주유 라인 구역 찍기 → config.json")
    parser.add_argument("--config", default="config.json")
    parser.add_argument("--source", help="설정의 source 대신 사용 (웹캠 번호/사진/영상 파일)")
    parser.add_argument("--keep-auto", action="store_true", help="저장해도 auto_zones 를 그대로 둠")
    args = parser.parse_args()

    cfg = load_config(args.config)
    source = cfg.source if args.source is None else (int(args.source) if args.source.isdigit() else args.source)
    frame = grab_frame(source)
    check_size(source, frame)
    lines = sorted(cfg.cm_lines, key=lambda z: z.line_num)
    n_pts = 4 * len(lines)
    pts: list[tuple[int, int]] = []

    def draw():
        v = frame.copy()
        for z in lines:              # 지금 config 좌표 (회색)
            cv2.polylines(v, [np.array(z.outer, np.int32)], True, (150, 150, 150), 1)
        for k in range(0, len(pts), 4):
            q = np.array(pts[k:k + 4], np.int32)
            cv2.polylines(v, [q], len(q) == 4, (255, 0, 255), 2)
            if len(q) == 4:
                cv2.putText(v, f"LINE {lines[k // 4].line_num}", tuple(map(int, q[0])), 0, 0.7, (255, 0, 255), 2)
        for p in pts:
            cv2.circle(v, p, 4, (0, 0, 255), -1)
        if len(pts) < n_pts:
            i = len(pts)
            msg = f"click LINE {lines[i // 4].line_num} {CORNERS[i % 4]}  ({i + 1}/{n_pts})   r=undo  q=quit"
        else:
            msg = "done: Enter/Space = save to config   r=undo  q=quit"
        cv2.rectangle(v, (0, 0), (v.shape[1], 34), (0, 0, 0), -1)
        cv2.putText(v, msg, (8, 24), 0, 0.7, (255, 255, 255), 2)
        cv2.imshow("pick_zones", v)

    def on_mouse(ev, x, y, *_):
        if ev == cv2.EVENT_LBUTTONDOWN and len(pts) < n_pts:
            pts.append((int(x), int(y)))
            draw()

    cv2.namedWindow("pick_zones", cv2.WINDOW_AUTOSIZE)
    cv2.setMouseCallback("pick_zones", on_mouse)
    draw()
    print(f"라인 {len(lines)}개 × 4점: 뒤-왼 → 뒤-오 → 앞-오 → 앞-왼 순서로 테이프 바깥 모서리를 클릭하세요.")
    while True:
        k = cv2.waitKey(30) & 0xFF
        if k == ord("r") and pts:
            pts.pop()
            draw()
        elif k in (13, 32) and len(pts) == n_pts:
            quads = [pts[i:i + 4] for i in range(0, n_pts, 4)]
            try:
                save_zones(Path(args.config), quads, args.keep_auto)
            except ValueError as e:
                print("저장 안 함 (config.json 그대로):", e, "→ r 로 지우고 다시 찍으세요")
                continue
            print(f"저장: {args.config}")
            for z, q in zip(lines, quads):
                print(f"  LINE {z.line_num}: {[list(p) for p in q]}")
            print("auto_zones =", "그대로" if args.keep_auto else "false (찍은 좌표를 그대로 씀)")
            break
        elif k in (ord("q"), 27):
            print("저장하지 않고 끝")
            break
    cv2.destroyAllWindows()


if __name__ == "__main__":
    main()
