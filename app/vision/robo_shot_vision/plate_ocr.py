"""번호판 읽기 — 추가 학습한 korean_PP-OCRv5_mobile_rec + 번호판 형식 제약 디코딩 (Paddle 환경에서만 import)

모델은 글자 칸(약 40칸)마다 '어떤 글자일 확률'을 낸다 (CTC).
  자유 디코딩 : 칸마다 1등 글자 → 같은 글자 연속·빈칸 정리 ('99가99999' 같은 개수 오류 가능)
  형식 제약   : '숫자 2~3 + 한글 1 + 숫자 4' 모양인 답 중 확률이 가장 높은 경로 (Viterbi)
               → 숫자 개수 오류가 원리상 나오지 않음. score = 경로 평균 log 확률
측정 (FUEL:ON, 학습에 안 쓴 영상 129개): 1장 99.7% · 9장 투표 100% · 오확정 0 · 22ms/장 (RTX 5080)
"""
import math
from pathlib import Path

import cv2
import numpy as np
import yaml


class Reader:
    def __init__(self, model_dir):
        import paddle.inference as pi
        d = Path(model_dir)
        cfg = yaml.safe_load((d / "inference.yml").read_text())
        chars = cfg["PostProcess"]["character_dict"]
        self.chars = ["<blank>"] + list(chars) + [" "]
        self.digit_idx = [i for i, c in enumerate(self.chars) if c in "0123456789"]
        self.hangul_idx = [i for i, c in enumerate(self.chars) if len(c) == 1 and "가" <= c <= "힣"]
        conf = pi.Config(str(d / "inference.json"), str(d / "inference.pdiparams"))
        conf.enable_use_gpu(500, 0)
        conf.disable_glog_info()
        self.pred = pi.create_predictor(conf)

    def probs(self, img):
        h, w = img.shape[:2]
        nw = min(320, int(math.ceil(48 * w / h)))
        x = cv2.resize(img, (nw, 48)).astype(np.float32) / 255.0
        x = (x - 0.5) / 0.5
        pad = np.zeros((48, 320, 3), np.float32); pad[:, :nw] = x
        x = pad.transpose(2, 0, 1)[None]
        ih = self.pred.get_input_handle(self.pred.get_input_names()[0])
        ih.reshape(x.shape); ih.copy_from_cpu(x)
        self.pred.run()
        return self.pred.get_output_handle(self.pred.get_output_names()[0]).copy_to_cpu()[0]   # T × C (softmax)

    def free(self, P):
        idx = P.argmax(1); out, prev = [], 0
        for i in idx:
            if i != prev and i != 0:
                out.append(self.chars[i])
            prev = i
        return "".join(out).replace(" ", "")

    def constrained(self, P, templates=("DDHDDDD", "DDDHDDDD")):
        L = np.log(np.clip(P, 1e-12, 1))
        best = ("", -1e9)
        for tpl in templates:
            r = self._viterbi(L, tpl)
            if r[1] > best[1]:
                best = r
        return best

    def _viterbi(self, L, tpl):
        """정확한 Viterbi + 역추적. 상태: blank[i] (글자 i 개 낸 뒤 빈칸), ch[i][k] (i 번째 글자 = 후보 k).
        같은 글자가 연달아 오려면 사이에 빈칸이 있어야 함 (CTC 규칙)."""
        T = L.shape[0]
        sets = [np.array(self.digit_idx if t == "D" else self.hangul_idx) for t in tpl]
        n = len(tpl)
        NEG = -1e18
        blank = np.full(n + 1, NEG); blank[0] = L[0, 0]
        ch = [np.full(len(s), NEG) for s in sets]; ch[0] = L[0, sets[0]].copy()
        bp_b, bp_c = [], []          # 시점별 역추적 정보
        for t in range(1, T):
            nb = np.full(n + 1, NEG); bb = [None] * (n + 1)
            for i in range(n + 1):
                best, src = blank[i], ("b", i)
                if i > 0:
                    k = int(ch[i - 1].argmax())
                    if ch[i - 1][k] > best:
                        best, src = ch[i - 1][k], ("c", i - 1, k)
                nb[i] = best + L[t, 0]; bb[i] = src
            nc, bc = [], []
            for i in range(n):
                s = sets[i]
                val = ch[i].copy(); src = np.zeros(len(s), np.int64)          # 0: 같은 글자 유지
                fb = blank[i]
                m = fb > val; val = np.where(m, fb, val); src = np.where(m, 1, src)   # 1: 빈칸 뒤
                pk = np.full(len(s), -1)
                if i > 0:
                    prev = ch[i - 1]; ps = sets[i - 1]
                    order = np.argsort(prev)[-2:][::-1]
                    k1 = order[0]; k2 = order[1] if len(order) > 1 else order[0]
                    same = s == ps[k1]
                    dv = np.where(same, prev[k2], prev[k1]); dk = np.where(same, k2, k1)
                    if len(order) < 2:
                        dv = np.where(same, NEG, dv)
                    m = dv > val; val = np.where(m, dv, val); src = np.where(m, 2, src); pk = np.where(m, dk, pk)
                nc.append(val + L[t, s]); bc.append((src, pk))
            blank, ch = nb, nc
            bp_b.append(bb); bp_c.append(bc)
        # 끝: 글자 n 개 모두 낸 상태
        k = int(ch[n - 1].argmax())
        if blank[n] >= ch[n - 1][k]:
            state, final = ("b", n), blank[n]
        else:
            state, final = ("c", n - 1, k), ch[n - 1][k]
        text = [None] * n
        for t in range(T - 1, 0, -1):
            if state[0] == "b":
                state = bp_b[t - 1][state[1]]
            else:
                i, k = state[1], state[2]
                text[i] = self.chars[sets[i][k]]
                src, pk = bp_c[t - 1][i]
                state = ("c", i, k) if src[k] == 0 else (("b", i) if src[k] == 1 else ("c", i - 1, int(pk[k])))
        if state[0] == "c":
            text[state[1]] = self.chars[sets[state[1]][state[2]]]
        return "".join(c or "?" for c in text), float(final / T)

    def read(self, img):
        P = self.probs(img)
        return self.free(P), self.constrained(P)
