"""흰 테이프 구역 자동 찾기 (영상 처리, 학습 모델 아님).

카메라가 조금만 움직여도 고정 좌표는 틀어진다. 그래서
  - 프로그램 시작할 때 (구역이 비어 있으면) 테이프를 찾아 좌표를 정하고
  - 실행 중 구역이 비어 있을 때 가끔 다시 찾아, 조금 움직였으면 갱신 / 많이 움직였으면 경고한다.
차가 서 있는 동안에는 테이프가 가려지므로 좌표를 바꾸지 않는다.

find_zones(img) → [바깥 4점, ...]  (화면 위쪽 = 카메라에서 먼 구역부터)
  4점 순서: 뒤-왼, 뒤-오, 앞-오, 앞-왼 (= 화면 TL, TR, BR, BL)
"""

import numpy as np

MIN_HOLE = 8000     # 구역 안쪽 넓이 최소 (픽셀)
TRIES = [(45, 190, 256), (50, 180, 256), (18, 140, 210), (20, 150, 205), (15, 150, 215), (25, 140, 200)]


def _order(p):
    p = np.array(p, float)
    s, d = p.sum(1), np.diff(p, axis=1).ravel()
    return [[int(v) for v in p[i]] for i in (s.argmin(), d.argmin(), s.argmax(), d.argmax())]


def _quad(c):
    import cv2

    hull = cv2.convexHull(c)
    q = cv2.approxPolyDP(hull, 0.02 * cv2.arcLength(hull, True), True).reshape(-1, 2)
    if len(q) != 4:
        q = cv2.boxPoints(cv2.minAreaRect(c))
    return _order(q)


def _tape_mask(img, s_max, v_min, v_bright):
    """흰 테이프: 채도가 아주 낮거나 아주 밝음 (나무 책상은 노란 기가 있어 채도가 조금 있음)"""
    import cv2

    _, S, V = cv2.split(cv2.cvtColor(img, cv2.COLOR_BGR2HSV))
    m = (((S < s_max) & (V > v_min)) | ((V > v_bright) & (S < 55))).astype(np.uint8) * 255
    m = cv2.morphologyEx(m, cv2.MORPH_OPEN, np.ones((3, 3), np.uint8))
    return cv2.morphologyEx(m, cv2.MORPH_CLOSE, np.ones((9, 9), np.uint8))


def _outer_from_inner(m, inner, max_w=80):
    """안쪽 사각형 각 변에서 바깥으로 걸어가며 테이프 두께(중앙값)를 재서 바깥 사각형 계산"""
    P = np.array(inner, float)
    c = P.mean(0)
    lines = []
    for i in range(4):
        a, b = P[i], P[(i + 1) % 4]
        d = (b - a) / np.linalg.norm(b - a)
        n = np.array([d[1], -d[0]])
        if np.dot((a + b) / 2 - c, n) < 0:
            n = -n
        widths = []
        for t in np.linspace(0.15, 0.85, 25):
            p = a + (b - a) * t
            w = 0
            for k in range(3, max_w):
                x, y = (p + n * k).astype(int)
                if not (0 <= x < m.shape[1] and 0 <= y < m.shape[0]) or m[y, x] == 0:
                    break
                w = k
            widths.append(w)
        lines.append([a, n, d, float(np.median(widths))])
    ws = [ln[3] for ln in lines]
    for ln in lines:   # 한 변만 두껍게 나오면(옆의 밝은 물체) 다른 변 기준으로 자름
        ln[3] = min(ln[3], 1.6 * float(np.median([w for w in ws if w != ln[3]] or ws)))
    lines = [(a + n * w, d) for a, n, d, w in lines]
    out = []
    for i in range(4):
        (p1, d1), (p2, d2) = lines[i - 1], lines[i]
        t = np.linalg.solve(np.array([d1, -d2]).T, p2 - p1)
        out.append(p1 + d1 * t[0])
    return _order(out)


def find_zones(img, expect=2):
    """테이프 구역 바깥 4점 목록. 화면 위(먼 쪽)부터. expect 개를 못 찾으면 None."""
    import cv2

    for s_max, v_min, v_bright in TRIES:
        m = _tape_mask(img, s_max, v_min, v_bright)
        cnts, hier = cv2.findContours(m, cv2.RETR_TREE, cv2.CHAIN_APPROX_SIMPLE)
        found = []
        for j, k in enumerate(cnts):
            if hier[0][j][3] == -1 or cv2.contourArea(k) < MIN_HOLE:
                continue
            if cv2.contourArea(k) / cv2.contourArea(cv2.convexHull(k)) < 0.9:   # 사각형 구멍만
                continue
            inner = _quad(k)
            if len({tuple(p) for p in inner}) < 4:   # 꼭짓점이 겹친 후보(정확히 45도 등)는 외곽 계산 전에 제외
                continue
            outer = _outer_from_inner(m, inner)
            if len({tuple(p) for p in outer}) < 4:
                continue
            found.append(outer)
        if len(found) == expect:
            return sorted(found, key=lambda q: np.mean([p[1] for p in q]))
    return None


def max_shift(a, b):
    """두 4점 사이 가장 많이 움직인 꼭짓점 거리 (px)"""
    return float(max(np.hypot(p[0] - q[0], p[1] - q[1]) for p, q in zip(a, b)))
