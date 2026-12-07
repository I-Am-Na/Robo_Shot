import type { LineNum } from '@/types/api';
import { announceKioskOpen, getOpenKioskLines, hasOpenKiosk, subscribeKioskPresence } from './kioskPresence';

beforeEach(() => {
  vi.useFakeTimers();
  localStorage.clear();
});

afterEach(() => {
  vi.useRealTimers();
  localStorage.clear();
});

it('tracks open kiosk window by lineNum and clears on unmount', () => {
  expect(hasOpenKiosk()).toBe(false);
  expect(getOpenKioskLines()).toEqual([]);
  const stop = announceKioskOpen(1);
  expect(hasOpenKiosk()).toBe(true);
  expect(hasOpenKiosk(1)).toBe(true);
  expect(hasOpenKiosk(2)).toBe(false);
  expect(getOpenKioskLines()).toEqual([1]);
  stop();
  expect(hasOpenKiosk()).toBe(false);
  expect(getOpenKioskLines()).toEqual([]);
});

it('tracks multiple kiosk lines independently', () => {
  const stop1 = announceKioskOpen(1);
  const stop2 = announceKioskOpen(2);
  expect(getOpenKioskLines()).toEqual([1, 2]);
  stop1();
  expect(getOpenKioskLines()).toEqual([2]);
  expect(hasOpenKiosk(1)).toBe(false);
  expect(hasOpenKiosk(2)).toBe(true);
  stop2();
  expect(getOpenKioskLines()).toEqual([]);
  expect(hasOpenKiosk()).toBe(false);
});

it('notifies subscribers when open kiosk lines change or expire', () => {
  const changes: LineNum[][] = [];
  const unsubscribe = subscribeKioskPresence((lines) => changes.push(lines));

  const stop1 = announceKioskOpen(1);
  vi.advanceTimersByTime(2100);
  expect(changes).toEqual([[1]]);

  const stop2 = announceKioskOpen(2);
  vi.advanceTimersByTime(2100);
  expect(changes).toEqual([[1], [1, 2]]);

  stop1();
  vi.advanceTimersByTime(2100);
  expect(changes).toEqual([[1], [1, 2], [2]]);

  stop2();
  vi.advanceTimersByTime(2100);
  expect(changes).toEqual([[1], [1, 2], [2], []]);

  unsubscribe();
});
