import type { ArmPose, DoorState } from '@/components/organisms/RobotScene';

/**
 * 로봇이 보고하는 11단계. 순서·이름은 로봇 쪽(robo_shot_bridge/motion_steps.py, Fueling.action)과 같다.
 *  1~5 주유구 연결 / 6 주유(모의) / 7~10 연결 해제 / 11 대기 자세
 */
export const ROBOT_STEPS = [
  '커버 열기',
  '캡 열기',
  '캡 보관',
  '노즐 집기',
  '노즐 넣기',
  '주유',
  '노즐 반납',
  '캡 집기',
  '캡 닫기',
  '커버 닫기',
  '대기 자세',
] as const;

export const ROBOT_STEP_COUNT = ROBOT_STEPS.length;
/** 모의 주유 단계 */
export const DISPENSE_STEP = 6;

/** 단계별 고객 안내 (왼쪽 그림 아래) */
export const ROBOT_STEP_TEXT: Record<number, string> = {
  1: '주유구 커버를 열고 있습니다',
  2: '주유구 캡을 열고 있습니다',
  3: '주유구 캡을 열고 있습니다',
  4: '노즐을 집고 있습니다',
  5: '노즐을 주유구에 넣고 있습니다',
  6: '노즐을 연결하고 연료를 넣고 있습니다',
  7: '노즐을 빼서 반납하고 있습니다',
  8: '주유구 캡을 닫고 있습니다',
  9: '주유구 캡을 닫고 있습니다',
  10: '주유구 커버를 닫고 있습니다',
  11: '로봇이 대기 자세로 돌아가고 있습니다',
};

/** 로봇 보고 단계 → 그림 속 팔 자세. 보고가 없으면 대기 자세 (움직였다고 그리지 않는다). */
export function poseFor(robotStep: number | null): ArmPose {
  if (robotStep === null || robotStep >= ROBOT_STEP_COUNT) return 'rest';
  if (robotStep === 5 || robotStep === DISPENSE_STEP) return 'reach';
  return 'approach';
}

/** 커버는 1단계에 열리고 10단계에 닫힌다. */
export function doorFor(robotStep: number | null, sealed: boolean): DoorState {
  if (sealed) return 'sealed';
  if (robotStep !== null && robotStep >= 1 && robotStep < 10) return 'open';
  return 'closed';
}
