import type { FuelPriceResponse } from '@/types/api';
import { request } from './apiClient';

/** 모의 주유 단가 (원/L). 서버가 1시간마다 한국석유공사 전국 평균으로 갱신한다. */
export function getFuelPrices(): Promise<FuelPriceResponse> {
  return request<FuelPriceResponse>('/fuel-prices');
}

/** 화면 아래 작은 글씨: "전국 평균 1,650원/L · 12/01 기준" (기본값이면 "모의 단가 1,700원/L") */
export function unitPriceNote(prices: FuelPriceResponse | null, fuelType: string | null): string | null {
  if (!prices || !fuelType) return null;
  const price = fuelType === '경유' ? prices.diesel : fuelType === '휘발유' ? prices.gasoline : null;
  if (price === null) return null;
  const won = `${Math.round(price).toLocaleString('ko-KR')}원/L`;
  if (prices.source !== 'knoc') return `모의 단가 ${won}`;
  const day = prices.trade_date ? ` · ${prices.trade_date.slice(5).replace('-', '/')} 기준` : '';
  return `전국 평균 ${won}${day}`;
}
