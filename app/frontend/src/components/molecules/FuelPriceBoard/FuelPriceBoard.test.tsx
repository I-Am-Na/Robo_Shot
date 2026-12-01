import { render, screen } from '@testing-library/react';
import { FuelPriceBoard } from './FuelPriceBoard';
import type { FuelPriceResponse } from '@/types/api';

const live: FuelPriceResponse = {
  success: true, message: '', gasoline: 1853.48, diesel: 1840.88, source: 'knoc',
  trade_date: '2026-12-01', fetched_at: '2026-12-01T13:05:00',
};

it('shows 실시간 유가 with both prices and update time', () => {
  render(<FuelPriceBoard prices={live} fuelType="경유" />);
  expect(screen.getByText('실시간 유가')).toBeInTheDocument();
  expect(screen.getByText('1,853')).toBeInTheDocument();
  expect(screen.getByText('1,841')).toBeInTheDocument();
  expect(screen.getByText(/12\/01 13:05 갱신/)).toBeInTheDocument();
});

it('does not claim real-time when the server uses default prices', () => {
  render(<FuelPriceBoard prices={{ ...live, source: 'default', gasoline: 1700, diesel: 1600, fetched_at: null }} />);
  expect(screen.queryByText('실시간 유가')).not.toBeInTheDocument();
  expect(screen.getByText('기본 단가')).toBeInTheDocument();
  expect(screen.getByText('실시간 유가 연결 안 됨')).toBeInTheDocument();
});

it('renders nothing before prices arrive', () => {
  const { container } = render(<FuelPriceBoard prices={null} />);
  expect(container).toBeEmptyDOMElement();
});
