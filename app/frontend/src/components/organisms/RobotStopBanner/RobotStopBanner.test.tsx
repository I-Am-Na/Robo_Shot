import { fireEvent, render, screen } from '@testing-library/react';
import { RobotStopBanner } from './RobotStopBanner';
import type { RobotStop } from '@/types/api';

const stop: RobotStop = {
  id: 3, line_num: 1, car_num: '11가1111', status: 'confirmed', message: '로봇 move_stop 응답 확인',
  requested_at: '2026-12-01T14:00:00', acked_at: '2026-12-01T14:00:01', released_at: null,
};

it('renders nothing without an active stop', () => {
  const { container } = render(<RobotStopBanner stop={null} onRelease={vi.fn()} />);
  expect(container).toBeEmptyDOMElement();
});

it('shows robot confirmation and releases only after the admin confirms on-site check', () => {
  const onRelease = vi.fn();
  render(<RobotStopBanner stop={stop} onRelease={onRelease} />);
  expect(screen.getByText(/로봇이 멈춤을 확인함/)).toBeInTheDocument();

  fireEvent.click(screen.getByRole('button', { name: '정지 해제' }));
  expect(onRelease).not.toHaveBeenCalled(); // 한 번 더 확인
  expect(screen.getByText('노즐·캡·차량 상태를 현장에서 확인했나요?')).toBeInTheDocument();
  fireEvent.click(screen.getByRole('button', { name: '확인했고 해제' }));
  expect(onRelease).toHaveBeenCalledTimes(1);
});

it('tells the admin when the robot did not confirm the stop', () => {
  render(<RobotStopBanner stop={{ ...stop, status: 'failed', message: '정지 서비스가 없습니다' }} onRelease={vi.fn()} />);
  expect(screen.getByText(/현장 비상 정지 필요/)).toBeInTheDocument();
  expect(screen.getByText(/정지 서비스가 없습니다/)).toBeInTheDocument();
});

it('warns that the stop cannot reach a disconnected robot', () => {
  render(<RobotStopBanner stop={{ ...stop, status: 'requested', message: null }} robotOffline onRelease={vi.fn()} />);
  expect(screen.getByText(/정지 명령이 전달되지 않습니다/)).toBeInTheDocument();
});
