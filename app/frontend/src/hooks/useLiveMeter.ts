import { useEffect, useRef, useState } from 'react';

/**
 * 마지막 보고보다 이만큼(초 × 속도) 앞서 나가면 서서히 느려진다.
 * 딱 멈추지 않고 부드럽게 감속해서, 다음 보고가 조금 늦어도 숫자가 '툭툭' 끊기지 않는다.
 */
const MAX_LEAD_S = 1.5;
/** 속도는 이 시간 이상 쌓인 보고로 계산한다 (짧으면 도착 시각 흔들림이 커서) */
const MIN_RATE_SPAN_S = 0.8;

const reduceMotion = () =>
  typeof window !== 'undefined' && window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;

interface MeterState {
  value: number; // 지금 화면 값
  firstVal: number | null; // 이번 주유에서 처음 받은 보고 값
  firstT: number; // 그 시각 (ms)
  lastVal: number | null; // 마지막 보고 값
  lastT: number; // 마지막 보고 시각 (ms)
  rate: number; // 속도 (단위/초)
}

/**
 * 주유기 계량기처럼 끊김 없이 올라가는 숫자.
 *
 * 모의 주유는 일정한 속도(유량 × 단가)로 올라간다. 서버 보고는 0.5~1초 간격으로 흔들리며 오므로,
 * 바로 앞 두 보고가 아니라 '이번 주유의 첫 보고 → 마지막 보고' 평균으로 속도를 구한다 (흔들림이 평균돼 일정함).
 * - 보고 사이는 그 속도로 매 프레임 채운다.
 * - 마지막 보고보다 너무 앞서면 tanh 곡선으로 서서히 느려진다 (딱 멈추지 않음).
 * - 화면 값은 절대 내려가지 않고, cap(결제 금액)을 넘지 않는다.
 * - live=false(주유 단계가 아님)면 보고 값을 그대로 보여준다.
 */
export function useLiveMeter(reported: number | null, live: boolean, cap: number | null = null): number | null {
  const [shown, setShown] = useState<number | null>(reported);
  const s = useRef<MeterState>({
    value: reported ?? 0,
    firstVal: reported,
    firstT: now(),
    lastVal: reported,
    lastT: now(),
    rate: 0,
  });

  // 새 보고: 속도 갱신
  useEffect(() => {
    const st = s.current;
    if (reported === null) {
      Object.assign(st, { value: 0, firstVal: null, lastVal: null, rate: 0 });
      setShown(null);
      return;
    }
    const t = now();
    if (st.lastVal === null || !live || reported < st.lastVal) {
      // 처음 값, 주유 단계가 아님, 새 주유 → 그대로 두고 여기서부터 잰다
      Object.assign(st, { value: reported, firstVal: reported, firstT: t, lastVal: reported, lastT: t, rate: 0 });
      setShown(reported);
      return;
    }
    if (reported > st.lastVal) {
      const span = (t - st.firstT) / 1000;
      if (st.firstVal !== null && span >= MIN_RATE_SPAN_S) {
        st.rate = (reported - st.firstVal) / span; // 이번 주유 전체 평균 속도
      } else {
        const dt = (t - st.lastT) / 1000;
        if (dt > 0.05) st.rate = (reported - st.lastVal) / dt; // 처음 1초 남짓은 직전 구간으로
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
      if (st.lastVal !== null && st.rate > 0) {
        const lead = st.rate * ((t - st.lastT) / 1000); // 마지막 보고 뒤로 이만큼 더 갔을 것
        const maxLead = st.rate * MAX_LEAD_S;
        let target = st.lastVal + maxLead * Math.tanh(lead / maxLead); // 앞설수록 부드럽게 감속
        if (cap !== null) target = Math.min(target, cap);
        if (target > st.value) {
          // 평소: 그 속도로. 보고가 크게 뛰어 뒤처졌으면 부드럽게 따라잡는다.
          const gap = target - st.value;
          const step = Math.max(st.rate * dt, gap * Math.min(1, dt * 4));
          st.value = Math.min(target, st.value + step);
          setShown(st.value);
        }
      } else if (st.lastVal !== null && st.lastVal > st.value) {
        st.value = st.lastVal;
        setShown(st.value);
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
