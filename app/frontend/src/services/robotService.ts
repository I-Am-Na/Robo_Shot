import type { RobotAction, RobotActionListResponse, RobotLinkResponse } from '@/types/api';
import { request } from './apiClient';

/** 해당 차량의 가장 최근 로봇 실행 기록. 없으면 null (로봇 노드가 아직 안 붙은 경우 등). */
export async function getLatestRobotAction(carNum: string): Promise<RobotAction | null> {
  const res = await request<RobotActionListResponse>(
    `/robot/actions?limit=1&car_num=${encodeURIComponent(carNum)}`,
  );
  return res.actions[0] ?? null;
}

/** 로봇 PC(server_bridge) 연결 상태 */
export function getRobotLink(): Promise<RobotLinkResponse> {
  return request<RobotLinkResponse>('/robot/link');
}
