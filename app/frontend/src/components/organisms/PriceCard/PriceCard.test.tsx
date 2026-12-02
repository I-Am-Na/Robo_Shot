import { render, screen } from '@testing-library/react';
import { PriceCard } from './PriceCard';

it('shows national average prices with the source date', () => {
  render(<PriceCard prices={{ success: true, message: '', gasoline: 1853.4, diesel: 1841, source: 'knoc', trade_date: '2026-12-02', fetched_at: null }} />);
  expect(screen.getByText('1,853')).toBeInTheDocument();
  expect(screen.getByText('1,841')).toBeInTheDocument();
  expect(screen.getByText('한국석유공사 · 12/02 기준')).toBeInTheDocument();
});

it('says default prices when the API key is missing', () => {
  render(<PriceCard prices={{ success: true, message: '', gasoline: 1700, diesel: 1600, source: 'default', trade_date: null, fetched_at: null }} />);
  expect(screen.getByText('기본 단가')).toBeInTheDocument();
});
