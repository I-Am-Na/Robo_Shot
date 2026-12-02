import type { BaseResponse, FuelType } from '@/types/api';
import { request } from './apiClient';

/**
 * 결제 QR에 넣을 테스트 결제 링크.
 * 휴대폰으로 찍으려면 PC의 IP 주소로 접속할 수 있어야 하므로
 * VITE_PUBLIC_BASE_URL (예: http://192.168.0.10:5173) 을 설정한다. 없으면 현재 접속 주소를 쓴다.
 * 실제 결제사 연동 시 이 함수만 결제사 링크를 돌려주도록 바꾸면 된다.
 */
/** 결제 QR 제한시간: 이 안에 결제하지 않으면 키오스크는 주문 화면으로 돌아가고 서버도 결제를 거절한다 */
export const PAYMENT_TIMEOUT_MS = 2 * 60 * 1000;
/** 제한시간 직전 결제가 화면(1.5초마다 조회)에 잡힐 여유. 이 뒤에 주문 화면으로 돌아간다 */
export const PAYMENT_GRACE_MS = 2000;

export function buildPaymentUrl(carNum: string, fuelType: FuelType, amount: number, expiresAt?: number): string {
  const base = import.meta.env.VITE_PUBLIC_BASE_URL || window.location.origin;
  const params = new URLSearchParams({ car: carNum, fuel: fuelType, amount: String(amount) });
  if (expiresAt) params.set('exp', String(expiresAt));
  return `${base.replace(/\/$/, '')}/pay?${params.toString()}`;
}

export interface ReceiptInfo {
  carNum: string;
  fuelType: string;
  /** 실제 주유 금액(원) */
  amount: number;
  liters: number | null;
  /** 주유를 마친 시각 (epoch ms) */
  at: number;
}

/** 완료 화면 영수증 QR: 휴대폰으로 열리는 /receipt 페이지 주소 (서버 저장 없이 값이 주소에 담긴다) */
export function buildReceiptUrl(r: ReceiptInfo): string {
  const base = import.meta.env.VITE_PUBLIC_BASE_URL || window.location.origin;
  const params = new URLSearchParams({ car: r.carNum, fuel: r.fuelType, amount: String(Math.round(r.amount)), at: String(r.at) });
  if (r.liters !== null) params.set('liters', r.liters.toFixed(2));
  return `${base.replace(/\/$/, '')}/receipt?${params.toString()}`;
}

/**
 * 결제 완료를 서버에 알린다. 성공하면 true.
 * 서버는 차량을 paid로 바꾸고, 로봇은 GET /robot/task polling으로 받아 주유를 시작한다.
 */
export async function pay(carNum: string, fuelType: FuelType, amount: number, expiresAt?: number | null): Promise<boolean> {
  const res = await request<BaseResponse>(`/car/${encodeURIComponent(carNum)}/pay`, {
    method: 'PUT',
    // expires_at 이 지났으면 서버가 410 으로 거절한다 (키오스크는 이미 주문 화면으로 돌아감)
    body: JSON.stringify({ fuel_type: fuelType, amount, ...(expiresAt ? { expires_at: expiresAt } : {}) }),
  });
  return res.success;
}
