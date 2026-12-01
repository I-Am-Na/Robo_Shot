import { act, fireEvent, render, screen } from '@testing-library/react';
import { KioskPage } from './KioskPage';
import { getActiveStop, requestStop, releaseStop } from '@/services/robotStopService';
import type { RobotStop } from '@/types/api';

vi.mock('@/services/robotStopService');
it('keeps a retried stop from another line until a newer poll observes release', async () => {
  vi.useFakeTimers();
  vi.stubGlobal('fetch', vi.fn().mockRejectedValue(new Error('offline')));
  try {
    let finishOld!: (value: null) => void;
    vi.mocked(getActiveStop).mockResolvedValue(null).mockImplementationOnce(
      () => new Promise((resolve) => { finishOld = resolve; }),
    );
    const stop: RobotStop = { id: 9, line_num: 2, car_num: null, status: 'confirmed',
      message: null, requested_at: '2026-12-01T12:00:00', acked_at: null, released_at: null };
    vi.mocked(requestStop).mockRejectedValueOnce(new Error()).mockResolvedValueOnce(stop);
    vi.mocked(releaseStop).mockRejectedValueOnce(new Error());
    render(<KioskPage line={1} embedded />);
    const click = async (name: string) => act(async () => {
      fireEvent.click(screen.getByRole('button', { name }));
    });
    await click('긴급 정지');
    await click('정지 요청 다시 보내기');
    await act(async () => finishOld(null));
    expect(screen.getByText('로봇이 동작을 멈췄습니다.')).toBeVisible();
    await click('정지 해제 (개발 모드)');
    expect(releaseStop).toHaveBeenCalledWith(stop.id);
    expect(screen.getByText(/정지 해제에 실패했습니다/)).toBeVisible();
    expect(screen.getByText('로봇이 동작을 멈췄습니다.')).toBeVisible();
    await act(async () => vi.advanceTimersByTimeAsync(1000));
    expect(screen.getByRole('button', { name: '긴급 정지' })).toBeVisible();
  } finally {
    vi.useRealTimers();
    vi.unstubAllGlobals();
  }
});
