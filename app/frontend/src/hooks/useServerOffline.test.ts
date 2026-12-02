import { act, renderHook } from '@testing-library/react';
import { useConnectionStore } from '@/stores/useConnectionStore';
import { OFFLINE_AFTER_MS, useServerOffline } from './useServerOffline';

beforeEach(() => {
  vi.useFakeTimers();
  useConnectionStore.setState({ okAt: null, failAt: null });
});
afterEach(() => vi.useRealTimers());

it('stays online while requests keep succeeding', () => {
  const { result } = renderHook(() => useServerOffline());
  act(() => useConnectionStore.getState().markOk());
  act(() => vi.advanceTimersByTime(OFFLINE_AFTER_MS * 2));
  expect(result.current.offline).toBe(false);
});

it('goes offline only after failures last longer than the threshold, and recovers on success', () => {
  const { result } = renderHook(() => useServerOffline());
  act(() => useConnectionStore.getState().markOk());
  act(() => {
    vi.advanceTimersByTime(1000);
    useConnectionStore.getState().markFail();
  });
  expect(result.current.offline).toBe(false); // 한 번 실패는 아직

  act(() => vi.advanceTimersByTime(OFFLINE_AFTER_MS));
  expect(result.current.offline).toBe(true);
  expect(result.current.sinceMs).toBeGreaterThanOrEqual(OFFLINE_AFTER_MS);

  act(() => useConnectionStore.getState().markOk());
  expect(result.current.offline).toBe(false);
});

it('counts from page open when the server never answered', () => {
  const { result } = renderHook(() => useServerOffline());
  act(() => useConnectionStore.getState().markFail());
  act(() => vi.advanceTimersByTime(OFFLINE_AFTER_MS + 1000));
  expect(result.current).toEqual({ offline: true, sinceMs: null });
});
