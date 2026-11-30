import type { ArmPose, DoorState } from '@/components/organisms/RobotScene';

/** 로봇(fueling_action_server)이 보고하는 7단계. 순서·이름은 로봇 쪽과 같다. */
export const ROBOT_STEPS = [
  '주유구 커버 개방',
  '주유캡 개방·거치',
  '노즐 파지',
  '노즐 삽입',
  '주유',
  '노즐 회수·거치',
  '주유캡·커버 체결',
] as const;

/** 로봇 보고 단계 → 그림 속 팔 자세. 보고가 없으면 대기 자세 (움직였다고 그리지 않는다). */
export function poseFor(robotStep: number | null): ArmPose {
  if (robotStep === null || robotStep >= 7) return 'rest';
  if (robotStep <= 3 || robotStep === 6) return 'approach';
  return 'reach';
}

export function doorFor(robotStep: number | null, sealed: boolean): DoorState {
  if (sealed) return 'sealed';
  if (robotStep !== null && robotStep >= 1 && robotStep < 7) return 'open';
  return 'closed';
}
