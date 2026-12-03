import { fireEvent, render, screen } from '@testing-library/react';
import { AlertBoard } from './AlertBoard';
import type { Alert } from '@/types/api';

const base: Alert = {
  id: 1, kind: 'help', line_num: 1, car_num: '11가1111', message: null, status: 'open',
  created_at: '2026-12-01T13:00:00', acknowledged_at: null, resolved_at: null,
};
const NOW = new Date('2026-12-01T13:03:10+09:00').getTime();

it('keeps an empty live status when there are no alerts', () => {
  render(<AlertBoard alerts={[]} now={NOW} onAcknowledge={vi.fn()} onResolve={vi.fn()} />);
  expect(screen.getByRole('status')).toBeEmptyDOMElement();
});

it('shows kind, line, elapsed time and lets admin acknowledge / resolve', () => {
  const onAck = vi.fn();
  const onResolve = vi.fn();
  render(
    <AlertBoard
      alerts={[
        { ...base, id: 2, kind: 'fault', line_num: 2, message: '6단계 주유 실패: STOPPED' },
        { ...base, status: 'acknowledged', acknowledged_at: '2026-12-01T13:01:00' },
      ]}
      now={NOW}
      onAcknowledge={onAck}
      onResolve={onResolve}
    />,
  );
  expect(screen.getByText('로봇 주유 실패')).toBeInTheDocument();
  expect(screen.getByText('6단계 주유 실패: STOPPED')).toBeInTheDocument();
  expect(screen.getAllByText('3분 전')).toHaveLength(2);
  expect(screen.getByText('확인 안 함 1건 · 전체 2건')).toBeInTheDocument();
  expect(screen.getByText('확인함')).toBeInTheDocument();

  // 확인 버튼은 아직 확인 안 한 알림에만
  const ackButtons = screen.getAllByRole('button', { name: '확인' });
  expect(ackButtons).toHaveLength(1);
  fireEvent.click(ackButtons[0]);
  expect(onAck).toHaveBeenCalledWith(2);

  fireEvent.click(screen.getAllByRole('button', { name: '완료 처리' })[1]);
  expect(onResolve).toHaveBeenCalledWith(1);
});
