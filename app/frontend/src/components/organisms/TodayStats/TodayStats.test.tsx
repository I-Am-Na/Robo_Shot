import { render, screen } from '@testing-library/react';
import { TodayStats } from './TodayStats';

it('shows dashes until stats arrive', () => {
  render(<TodayStats stats={null} />);
  expect(screen.getAllByText('–')).toHaveLength(4);
});

it('shows today numbers and highlights failures', () => {
  render(<TodayStats stats={{ success: true, message: '', count: 18, succeeded: 17, failed: 1, amount: 912000, liters: 492.3, fail_rate: 5.6 }} />);
  expect(screen.getByText('18')).toBeInTheDocument();
  expect(screen.getByText('912,000')).toBeInTheDocument();
  expect(screen.getByText('492.3')).toBeInTheDocument();
  expect(screen.getByText(/건 · 5.6%/)).toBeInTheDocument();
});
