import type { BaseResponse } from '@/types/api';
import { request } from './apiClient';

/** status: 대기열·주유 상태만 초기화 / all: 테스트 데이터 전체 삭제 */
export type ResetScope = 'status' | 'all';

export interface ResetResponse extends BaseResponse {
  cars: number;
  payments: number;
  robot_actions: number;
}

/** 개발용: POST /dev/reset (백엔드 ENABLE_DEV_TOOLS=false 면 403) */
export async function resetData(scope: ResetScope): Promise<ResetResponse> {
  return request<ResetResponse>('/dev/reset', { method: 'POST', body: JSON.stringify({ scope }) });
}
