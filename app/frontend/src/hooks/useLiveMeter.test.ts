import { act, renderHook } from '@testing-library/react';
import { useLiveMeter } from './useLiveMeter';

// 시간과 화면 프레임을 직접 움직인다
let clock = 0;
let frames: FrameRequestCallback[] = [];
const frame = (ms: number) => {
  clock += ms;
  const run = frames;
  frames = [];
  run.forEach((f) => f(clock));
};

beforeEach(() => {
  clock = 0;
  frames = [];
  vi.spyOn(performance, 'now').mockImplementation(() => clock);
  vi.stubGlobal('requestAnimationFrame', (f: FrameRequestCallback) => frames.push(f));
  vi.stubGlobal('cancelAnimationFrame', () => undefined);
});
afterEach(() => {
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

const run = (ms: number) => act(() => { for (let t = 0; t < ms; t += 16) frame(16); });

it('keeps rising between reports at the estimated rate, never down, never over the cap', () => {
  const { result, rerender } = renderHook(({ v }) => useLiveMeter(v, true, 50000), { initialProps: { v: 0 } });
  run(1000);
  rerender({ v: 10000 }); // 1초에 1만 원
  run(500);
  const mid = result.current!;
  expect(mid).toBeGreaterThan(10000); // 보고 사이에도 계속 올라감
  run(500);
  expect(result.current!).toBeGreaterThan(mid);

  rerender({ v: 15000 }); // 추정보다 늦은 보고 → 내려가지 않음
  const before = result.current!;
  run(16);
  expect(result.current!).toBeGreaterThanOrEqual(before);

  run(10000); // 오래 지나도 결제 금액을 넘지 않음
  expect(result.current!).toBeLessThanOrEqual(50000);
});

it('shows the reported value as-is when not fueling', () => {
  const { result, rerender } = renderHook(({ v }) => useLiveMeter(v, false, 50000), { initialProps: { v: 50000 as number | null } });
  expect(result.current).toBe(50000);
  rerender({ v: null });
  expect(result.current).toBeNull();
});

it('rises smoothly with jittery report timing: no stalls between reports', () => {
  // 실제 주유: 초당 3,400원 일정. 보고는 0.6~1.4초 간격으로 흔들리며 도착
  const RATE = 3400;
  const { result, rerender } = renderHook(({ v }) => useLiveMeter(v, true, 100000), { initialProps: { v: 0 } });
  const gaps = [600, 1400, 700, 1300, 900, 1100, 600, 1400, 1000, 1000];
  let truth = 0;
  let prevShown = result.current!;
  let maxStallMs = 0;
  let stall = 0;
  gaps.forEach((gap, i) => {
    for (let t = 0; t < gap; t += 16) {
      act(() => frame(16));
      const v = result.current!;
      stall = v > prevShown ? 0 : stall + 16;
      if (i >= 2) maxStallMs = Math.max(maxStallMs, stall); // 속도를 알고 난 뒤부터
      prevShown = v;
    }
    truth += (RATE * gap) / 1000;
    rerender({ v: Math.floor(truth) });
  });
  // 속도를 안 뒤로는 숫자가 멈춰 있는 시간이 0.1초를 넘지 않는다 (보고가 1.4초 늦어도)
  expect(maxStallMs).toBeLessThanOrEqual(100);
  // 마지막 2초 동안 화면 속도가 실제 속도와 ±20% 안
  const start = result.current!;
  run(1000);
  rerender({ v: Math.floor(truth + RATE) });
  run(1000);
  const speed = (result.current! - start) / 2;
  expect(speed).toBeGreaterThan(RATE * 0.8);
  expect(speed).toBeLessThan(RATE * 1.2);
});
