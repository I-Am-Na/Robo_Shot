import { AdRecommendationCard } from '@/components/molecules';
import { RobotScene } from '@/components/organisms/RobotScene';
import type { AdRecommendation } from '@/types/api';
import { DISPENSE_STEP, doorFor, poseFor, ROBOT_STEP_TEXT } from './robotSteps';
import styles from './KioskPanels.module.css';
import { Figures } from './Figures';
import { RobotProgress, ScenePanel } from './ScenePanel';

export type FuelingStage = 'connecting' | 'fueling' | 'disconnecting';

export interface FuelingPanelProps {
  stage: FuelingStage;
  isLine: boolean;
  /** 로봇이 보고한 단계 (1~11). 보고가 없으면 null */
  robotStep: number | null;
  robotStepCount: number;
  /** 결제 금액 */
  amount: number | null;
  fuelType: string | null;
  /** 로봇이 보고한 주유 금액·주유량 (6단계에서 올라감). 보고가 없으면 null */
  dispensed?: number | null;
  liters?: number | null;
  /** 리터 계산에 쓴 단가 안내 */
  priceNote?: string | null;
  /** 주유 대기/진행 중 표시할 맞춤 광고 추천 결과 */
  adRecommendation?: AdRecommendation | null;
}

const COPY: Record<FuelingStage, { title: string; lead: string; next: string }> = {
  connecting: {
    title: '주유를 준비하고 있습니다',
    lead: '시동을 끈 채 차 안에서 기다려 주세요.',
    next: '로봇이 주유구를 열고 노즐을 연결합니다.',
  },
  fueling: {
    title: '주유 중입니다',
    lead: '차 안에서 기다려 주세요.',
    next: '결제한 금액까지 채우면 로봇이 노즐을 빼고 주유구를 닫습니다.',
  },
  disconnecting: {
    title: '주유를 마무리하고 있습니다',
    lead: '아직 출발하지 마세요.',
    next: '로봇이 노즐을 빼고 주유구를 닫으면 출발 안내가 나옵니다.',
  },
};

/** 로봇 상태를 고객 언어로. 보고가 없으면 움직인다고 말하지 않는다. */
function sceneTitle(robotStep: number | null): string {
  if (robotStep === null) return '로봇의 시작 신호를 기다리고 있습니다';
  return ROBOT_STEP_TEXT[robotStep] ?? '로봇이 작업하고 있습니다';
}

/** 3 주유구 연결 · 4 주유 중 · 5 연결 해제. 그림과 문구는 로봇 보고로만 바뀐다. */
export function FuelingPanel({ stage, robotStep, robotStepCount, amount, fuelType, dispensed = null, liters = null, priceNote = null, adRecommendation = null }: FuelingPanelProps) {
  const title = sceneTitle(robotStep);
  const copy = COPY[stage];
  return (
    <>
      <ScenePanel
        scene={
          <RobotScene
            pose={poseFor(robotStep)}
            carPresent
            door={doorFor(robotStep, false)}
            flowing={robotStep === DISPENSE_STEP}
            tone={robotStep === null ? 'unknown' : 'normal'}
            label={title}
          />
        }
        title={title}
      >
        <RobotProgress robotStep={robotStep} count={robotStepCount} />
      </ScenePanel>

      <section className={styles.task} aria-label="주유">
        <h1 key={copy.title} className={styles.title}>{copy.title}</h1>
        <p className={styles.lead}>{copy.lead}</p>

        <div className={styles.grow} />
        <Figures fuelType={fuelType} paid={amount} dispensed={dispensed} liters={liters} mock priceNote={priceNote} showProgress live={robotStep === DISPENSE_STEP} />
        {adRecommendation?.matched_ad && (
          <div style={{ marginTop: 24 }}>
            <AdRecommendationCard recommendation={adRecommendation} />
          </div>
        )}
        <div className={styles.grow} />

        <p className={styles.note} style={{ paddingTop: 28, borderTop: '1px solid var(--k-rule)' }}>{copy.next}</p>
      </section>
    </>
  );
}
