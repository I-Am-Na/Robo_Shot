/**
 * 고객용 키오스크 화면 단계 계산 (순수 함수, 테스트 대상).
 *
 * 서버 상태 → 화면:
 *   차량 없음                         → idle        (정차 안내)
 *   waiting                           → waiting     (앞 차량 주유 중)
 *   ready + QR 전                     → order       (1 차량 확인 · 주문)
 *   ready + QR 표시                   → payment     (2 결제 승인)
 *   paid  + 로봇 보고 없음/1~5단계     → connecting  (3 주유구 연결)
 *   paid  + 로봇 보고 6단계(모의 주유) → fueling     (4 주유 중)
 *   paid  + 로봇 보고 7~11단계         → disconnecting (5 연결 해제)
 *   paid  + 로봇 보고 실패/취소        → fault
 *   done  (완료 후 DONE_HOLD_MS 동안)  → done        (6 완료)
 *   긴급 정지 버튼                     → emergency
 *
 * 로봇 보고가 없으면 robotConfirmed=false 로 두고, 화면은 그 단계를 '확인됨'으로 표시하지 않는다.
 */
import type { CarItem, LineNum, RobotAction } from '@/types/api';

/** 로봇 11단계 중: 1~5 주유구 연결, 6 주유(모의), 7~11 연결 해제·복귀 */
const CONNECT_LAST = 5;
const DISPENSE = 6;
const ROBOT_STEPS_DEFAULT = 11;

export type KioskStage =
  | 'idle'
  | 'waiting'
  | 'order'
  | 'payment'
  | 'connecting'
  | 'fueling'
  | 'disconnecting'
  | 'fault'
  | 'done'
  | 'emergency';

export const STEP_LABELS = ['차량 확인', '결제 승인', '주유구 연결', '주유 중', '연결 해제', '완료'] as const;

/** 완료 화면을 보여주는 시간 (그 뒤엔 정차 안내로 돌아간다) */
export const DONE_HOLD_MS = 15_000;
const ACTIVE = ['ready', 'paid', 'waiting'];

export interface StageInput {
  line: LineNum;
  cars: CarItem[];
  /** 이 라인 차량의 최신 로봇 실행 기록 */
  action: RobotAction | null;
  /** 주문 화면이 QR까지 왔는지 (이 라인 차량 기준) */
  qrShown: boolean;
  emergency: boolean;
  now: number;
}

export interface StageResult {
  stage: KioskStage;
  car: CarItem | null;
  /** 상단 6단계 중 지금 단계 (1~6). 완료면 7 (모두 완료) */
  step: number;
  /** 로봇이 실제로 보고한 단계 (1~7). 보고 없으면 null */
  robotStep: number | null;
  robotStepCount: number;
  /** 로봇 보고가 있어 화면 상태를 확인할 수 있는지 */
  robotConfirmed: boolean;
}

const time = (iso: string | null) => (iso ? new Date(iso).getTime() : 0);

export function pickLineCar(cars: CarItem[], line: LineNum, now: number): CarItem | null {
  const onLine = cars.filter((c) => c.line_num === line);
  const latest = (list: CarItem[]) =>
    list.sort((a, b) => time(b.status_updated_at ?? b.updated_at) - time(a.status_updated_at ?? a.updated_at))[0] ??
    null;
  const active = latest(onLine.filter((c) => c.status !== null && ACTIVE.includes(c.status)));
  if (active) return active;
  const done = latest(onLine.filter((c) => c.status === 'done'));
  if (done && now - time(done.status_updated_at) < DONE_HOLD_MS) return done;
  return null;
}

/**
 * 이 라인에 진입했지만 주차선에 제대로 맞춰지지 않은 차량(is_line=false)을 찾는다.
 * - 첫 방문 미정렬: status === null
 * - 재방문 미정렬: status가 done/left이지만 updated_at이 status_updated_at보다 최근인 경우
 */
export function findMisalignedCar(cars: CarItem[], line: LineNum): CarItem | null {
  const candidates = cars.filter((c) => {
    if (c.line_num !== line || c.is_line) return false;
    if (c.status === null) return true;
    if (c.status === 'left' || c.status === 'done') {
      return time(c.updated_at) > time(c.status_updated_at);
    }
    return false;
  });
  return candidates.sort((a, b) => time(b.updated_at) - time(a.updated_at))[0] ?? null;
}

/** 대기 순서: 나보다 먼저 waiting이 된 차량 수 + 1 */
export function queuePosition(cars: CarItem[], car: CarItem): number {
  const mine = time(car.status_updated_at);
  return cars.filter((c) => c.status === 'waiting' && time(c.status_updated_at) < mine).length + 1;
}

export function computeStage(input: StageInput): StageResult {
  const car = pickLineCar([...input.cars], input.line, input.now);
  const a = input.action && car && input.action.car_num === car.car_num ? input.action : null;
  const robotStep = a?.step_index ?? null;
  const base = { car, robotStep, robotStepCount: a?.step_count ?? ROBOT_STEPS_DEFAULT, robotConfirmed: robotStep !== null };

  if (input.emergency) return { ...base, stage: 'emergency', step: stepOf(car, robotStep) };
  if (!car) return { ...base, stage: 'idle', step: 0 };

  switch (car.status) {
    case 'waiting':
      return { ...base, stage: 'waiting', step: 2 };
    case 'ready':
      return { ...base, stage: input.qrShown ? 'payment' : 'order', step: input.qrShown ? 2 : 1 };
    case 'done':
      return { ...base, stage: 'done', step: 7, robotConfirmed: a?.status === 'succeeded' };
    case 'paid': {
      if (a && ['failed', 'canceled'].includes(a.status)) return { ...base, stage: 'fault', step: stepOf(car, robotStep) };
      if (robotStep === null || robotStep <= CONNECT_LAST) return { ...base, stage: 'connecting', step: 3 };
      if (robotStep === DISPENSE) return { ...base, stage: 'fueling', step: 4 };
      return { ...base, stage: 'disconnecting', step: 5 };
    }
    default:
      return { ...base, stage: 'idle', step: 0 };
  }
}

function stepOf(car: CarItem | null, robotStep: number | null): number {
  if (!car) return 0;
  if (car.status === 'ready') return 1;
  if (car.status === 'paid') return robotStep === null || robotStep <= CONNECT_LAST ? 3 : robotStep === DISPENSE ? 4 : 5;
  if (car.status === 'done') return 7;
  return 1;
}
