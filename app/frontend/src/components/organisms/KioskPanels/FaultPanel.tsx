import { RobotScene } from '@/components/organisms/RobotScene';
import { poseFor, ROBOT_STEPS } from './robotSteps';
import styles from './KioskPanels.module.css';
import { ScenePanel } from './ScenePanel';

export interface FaultPanelProps {
  robotStep: number | null;
  message: string | null;
}

/** 로봇이 작업 실패·취소를 보고함 (주황). 자동으로 다시 시작하지 않는다. */
export function FaultPanel({ robotStep, message }: FaultPanelProps) {
  const where = robotStep ? `${ROBOT_STEPS[robotStep - 1]} 단계에서 멈췄습니다` : '작업 중 멈췄습니다';
  return (
    <>
      <ScenePanel
        scene={<RobotScene pose={poseFor(robotStep)} carPresent door={robotStep && robotStep < 7 ? 'open' : 'closed'} tone="warn" label="로봇 팔이 작업 중 멈춘 모습" />}
        title={where}
        text="로봇이 자동으로 다시 시작하지 않습니다."
        tone="warn"
      />
      <section className={styles.task} aria-label="주유 중단" aria-live="assertive">
        <p className={`${styles.eyebrow} ${styles.warn}`}>주유를 마치지 못했습니다</p>
        <h1 className={styles.title}>관리자가 확인할 때까지 차 안에서 기다려 주세요</h1>
        <p className={styles.lead}>노즐을 직접 빼거나 출발하지 마세요.</p>
        <div className={styles.grow} />
        {message && (
          <p className={styles.note} style={{ paddingTop: 28, borderTop: '1px solid var(--k-rule)' }}>로봇 메시지: {message}</p>
        )}
      </section>
    </>
  );
}
