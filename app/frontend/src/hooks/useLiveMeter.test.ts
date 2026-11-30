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
