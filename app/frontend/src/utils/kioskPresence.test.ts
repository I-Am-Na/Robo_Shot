import { announceKioskOpen, hasOpenKiosk, subscribeKioskPresence } from './kioskPresence';

beforeEach(() => {
  vi.useFakeTimers();
  localStorage.clear();
});

afterEach(() => {
  vi.useRealTimers();
  localStorage.clear();
});

it('tracks open kiosk window and clears on unmount', () => {
  expect(hasOpenKiosk()).toBe(false);
  const stop = announceKioskOpen();
  expect(hasOpenKiosk()).toBe(true);
  stop();
  expect(hasOpenKiosk()).toBe(false);
});

it('keeps presence true while at least one kiosk window remains open', () => {
  const stop1 = announceKioskOpen();
  const stop2 = announceKioskOpen();
  expect(hasOpenKiosk()).toBe(true);
  stop1();
  expect(hasOpenKiosk()).toBe(true);
  stop2();
  expect(hasOpenKiosk()).toBe(false);
});

it('notifies subscribers when presence changes or expires', () => {
  const changes: boolean[] = [];
  const unsubscribe = subscribeKioskPresence((open) => changes.push(open));

  const stop = announceKioskOpen();
  vi.advanceTimersByTime(2100);
  expect(changes).toEqual([true]);

  stop();
  vi.advanceTimersByTime(2100);
  expect(changes).toEqual([true, false]);

  unsubscribe();
});
