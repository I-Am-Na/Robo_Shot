import { useEffect, useRef, useState } from 'react';

/** 보고가 끊겼을 때 추정으로 더 올라가도 되는 시간 (초). 넘으면 다음 보고까지 멈춘다. */
const MAX_EXTRAPOLATE_S = 2.5;

const reduceMotion = () =>
  typeof window !== 'undefined' && window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;

interface MeterState {
  value: number; // 지금 화면 값
  lastVal: number | null; // 마지막 보고 값
  lastT: number; // 마지막 보고 시각 (ms)
  rate: number; // 추정 속도 (단위/초)
}

/**
 * 주유기 계량기처럼 끊김 없이 올라가는 숫자.
 *
 * 서버 보고는 1초 남짓 간격으로 오므로, 최근 보고들로 속도를 추정해 보고 사이를 그 속도로 채운다.
 * - 화면 값은 절대 내려가지 않는다 (추정이 앞서면 다음 보고까지 기다린다).
 * - cap(결제 금액)을 넘지 않는다.
 * - live=false(주유 단계가 아님)면 보고 값을 그대로 보여준다.
 */
export function useLiveMeter(reported: number | null, live: boolean, cap: number | null = null): number | null {
  const [shown, setShown] = useState<number | null>(reported);
  const s = useRef<MeterState>({ value: reported ?? 0, lastVal: reported, lastT: now(), rate: 0 });

  // 새 보고: 속도 추정 갱신
  useEffect(() => {
    const st = s.current;
    if (reported === null) {
      Object.assign(st, { value: 0, lastVal: null, rate: 0 });
      setShown(null);
      return;
    }
    const t = now();
    if (st.lastVal === null || !live || reported < st.lastVal) {
      // 처음 값, 주유 단계가 아님, 새 주유 → 그대로
      Object.assign(st, { value: reported, lastVal: reported, lastT: t, rate: live ? st.rate : 0 });
      setShown(reported);
      return;
    }
    if (reported > st.lastVal) {
      const dt = (t - st.lastT) / 1000;
      if (dt > 0.05) {
        const r = (reported - st.lastVal) / dt;
        st.rate = st.rate > 0 ? st.rate * 0.5 + r * 0.5 : r;
      }
      st.lastVal = reported;
      st.lastT = t;
    }
  }, [reported, live]);

  // 주유 중: 매 프레임 추정 값으로 올라감
  useEffect(() => {
    if (!live || typeof requestAnimationFrame === 'undefined') return;
    if (reduceMotion()) return; // 움직임 줄이기: 보고 값만 표시
    let raf = 0;
    let prev = now();
    const loop = () => {
      const t = now();
      const dt = Math.max(0, (t - prev) / 1000);
      prev = t;
      const st = s.current;
      if (st.lastVal !== null) {
        const ahead = Math.min((t - st.lastT) / 1000, MAX_EXTRAPOLATE_S);
        let target = st.lastVal + st.rate * ahead;
        if (cap !== null) target = Math.min(target, cap);
        if (target > st.value) {
          // 정상: 추정 속도로. 뒤처졌으면(보고가 크게 뛴 경우) 조금 더 빨리 따라잡는다.
          const gap = target - st.value;
          const step = Math.max(st.rate * dt, gap * Math.min(1, dt * 6));
          st.value = gap < 0.5 ? target : Math.min(target, st.value + step);
          setShown(st.value);
        }
      }
      raf = requestAnimationFrame(loop);
    };
    raf = requestAnimationFrame(loop);
    return () => cancelAnimationFrame(raf);
  }, [live, cap]);

  // 주유가 끝나면 보고 값 그대로
  return live ? shown : reported;
}

function now(): number {
  return typeof performance !== 'undefined' ? performance.now() : Date.now();
}
