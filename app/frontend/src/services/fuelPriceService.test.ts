import { unitPriceNote } from './fuelPriceService';
import type { FuelPriceResponse } from '@/types/api';

const knoc: FuelPriceResponse = {
  success: true, message: '', gasoline: 1650.4, diesel: 1520.6, source: 'knoc',
  trade_date: '2026-12-01', fetched_at: '2026-12-01T09:00:00',
};

describe('unitPriceNote', () => {
  it('shows national average with trade date', () => {
    expect(unitPriceNote(knoc, '휘발유')).toBe('전국 평균 1,650원/L · 12/01 기준');
    expect(unitPriceNote(knoc, '경유')).toBe('전국 평균 1,521원/L · 12/01 기준');
  });

  it('says mock price when server uses defaults', () => {
    expect(unitPriceNote({ ...knoc, source: 'default', gasoline: 1700, trade_date: null }, '휘발유')).toBe('모의 단가 1,700원/L');
  });

  it('returns null without prices or fuel type', () => {
    expect(unitPriceNote(null, '휘발유')).toBeNull();
    expect(unitPriceNote(knoc, null)).toBeNull();
  });
});
