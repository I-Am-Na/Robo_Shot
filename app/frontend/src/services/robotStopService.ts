import type { LineNum, RobotStop, RobotStopResponse } from '@/types/api';
import { request } from './apiClient';

/** 키오스크 [긴급 정지]: 서버에 정지 요청 → 로봇이 다음 polling에 정지 서비스를 부른다. */
export async function requestStop(lineNum: LineNum, carNum: string | null): Promise<RobotStop> {
  const res = await request<RobotStopResponse>('/robot/stop', {
    method: 'POST',
    body: JSON.stringify({ line_num: lineNum, car_num: carNum }),
  });
  return res.stop!;
}

/** 해제 전 긴급 정지 (없으면 null). '멈췄습니다'는 status=confirmed 일 때만. */
export async function getActiveStop(): Promise<RobotStop | null> {
  return (await request<RobotStopResponse>('/robot/stop')).stop;
}

/** 대시보드 [정지 해제]: 관리자가 현장을 확인한 뒤 → 로봇이 reset 한다. */
export async function releaseStop(stopId: number): Promise<RobotStop> {
  return (await request<RobotStopResponse>(`/robot/stop/release?stop_id=${stopId}`, { method: 'POST' })).stop!;
}
