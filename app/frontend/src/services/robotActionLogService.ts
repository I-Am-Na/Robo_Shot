import type { RobotActionLogListResponse } from '@/types/api';
import { request } from './apiClient';

/** 주유 건 하나의 단계별(최대 9개) 로그 */
export function getRobotActionLogs(actionId: number): Promise<RobotActionLogListResponse> {
  return request<RobotActionLogListResponse>(`/robot/actions/${actionId}/logs`);
}
