import { render, screen } from '@testing-library/react';
import type { RobotLinkResponse } from '@/types/api';
import { ConnectionStatus } from './ConnectionStatus';

const link = (over: Partial<RobotLinkResponse>): RobotLinkResponse => ({
  success: true, message: 'connected', connected: true, last_seen_at: '2026-12-02T10:00:00',
  seconds_since: 0.4, timeout_seconds: 3, ...over,
});

it('shows both connections healthy', () => {
  render(<ConnectionStatus serverOffline={false} robot={link({})} />);
  expect(screen.getByText('서버 연결 정상')).toBeInTheDocument();
  expect(screen.getByText('로봇 연결 정상')).toBeInTheDocument();
  expect(screen.queryByRole('alert')).not.toBeInTheDocument();
});

it('warns when the robot stopped polling', () => {
  render(<ConnectionStatus serverOffline={false} robot={link({ message: 'lost', connected: false, seconds_since: 75 })} />);
  expect(screen.getByRole('alert')).toHaveTextContent('로봇 연결 끊김 · 마지막 응답 1분 전');
});

it('says the robot never connected since server start', () => {
  render(<ConnectionStatus serverOffline={false} robot={link({ message: 'never', connected: false, last_seen_at: null, seconds_since: null })} />);
  expect(screen.getByRole('alert')).toHaveTextContent('로봇 연결 기록 없음');
});

it('cannot judge the robot while the server is unreachable', () => {
  render(<ConnectionStatus serverOffline robot={link({})} />);
  expect(screen.getByRole('alert')).toHaveTextContent('서버 연결 끊김');
  expect(screen.getByText('로봇 연결 확인 불가')).toBeInTheDocument();
});
