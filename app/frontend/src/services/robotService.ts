import type { RobotAction, RobotActionListResponse, RobotLinkResponse, TodayStatsResponse } from '@/types/api';
import { request } from './apiClient';

/** 해당 차량의 가장 최근 로봇 실행 기록. 없으면 null (로봇 노드가 아직 안 붙은 경우 등). */
export async function getLatestRobotAction(carNum: string): Promise<RobotAction | null> {
  const res = await request<RobotActionListResponse>(
    `/robot/actions?limit=1&car_num=${encodeURIComponent(carNum)}`,
  );
  return res.actions[0] ?? null;
}

/** 해당 차량의 로봇 실행 기록 목록 (최근 순, 최대 limit개) */
export async function listRobotActionsByCar(carNum: string, limit = 50): Promise<RobotAction[]> {
  const res = await request<RobotActionListResponse>(
    `/robot/actions?limit=${limit}&car_num=${encodeURIComponent(carNum)}`,
  );
  return res.actions;
}

/** 로봇 PC(server_bridge) 연결 상태 */
export function getRobotLink(): Promise<RobotLinkResponse> {
  return request<RobotLinkResponse>('/robot/link');
}

/** 오늘 끝난 주유 건수·금액·주유량·실패율 */
export function getTodayStats(): Promise<TodayStatsResponse> {
  return request<TodayStatsResponse>('/robot/stats/today');
}
