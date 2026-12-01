import type { Alert, AlertListResponse, AlertResponse, LineNum } from '@/types/api';
import { request } from './apiClient';

/** 관리자 호출 (키오스크). 같은 라인에 진행 중 알림이 있으면 서버가 그 알림을 돌려준다. */
export async function raiseAlert(kind: 'help' | 'emergency', lineNum: LineNum, carNum: string | null): Promise<Alert> {
  const res = await request<AlertResponse>('/alerts', {
    method: 'POST',
    body: JSON.stringify({ kind, line_num: lineNum, car_num: carNum }),
  });
  return res.alert!;
}

/** 이 라인의 진행 중(open·acknowledged) 알림. 없으면 null (키오스크) */
export async function getActiveAlert(lineNum: LineNum): Promise<Alert | null> {
  const res = await request<AlertListResponse>(`/alerts?active=true&line_num=${lineNum}&limit=1`);
  return res.alerts[0] ?? null;
}

/** 처리 안 된 알림 전부 (대시보드) */
export async function listActiveAlerts(): Promise<Alert[]> {
  const res = await request<AlertListResponse>('/alerts?active=true&limit=50');
  return res.alerts;
}

export async function acknowledgeAlert(id: number): Promise<Alert> {
  return (await request<AlertResponse>(`/alerts/${id}/ack`, { method: 'PUT' })).alert!;
}

export async function resolveAlert(id: number): Promise<Alert> {
  return (await request<AlertResponse>(`/alerts/${id}/resolve`, { method: 'PUT' })).alert!;
}

export const ALERT_KIND_LABEL: Record<Alert['kind'], string> = {
  help: '도움 요청',
  emergency: '긴급 정지 · 관리자 호출',
  fault: '로봇 주유 실패',
};
