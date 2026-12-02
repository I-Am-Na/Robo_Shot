import { AdRecommendationCard } from '@/components/molecules';
import { LineOverview } from '@/components/organisms/LineOverview';
import type { AdRecommendation } from '@/types/api';
import styles from './KioskPanels.module.css';
import { ScenePanel } from './ScenePanel';

export interface WaitingPanelProps {
  myLine: 1 | 2;
  busyLine: 1 | 2 | null;
  position: number;
  /** 대기 중 표시할 맞춤 광고 추천 결과 */
  adRecommendation?: AdRecommendation | null;
}

/** 대기: 로봇 1대가 다른 라인 차량을 주유 중 (주황). 근거 없는 예상 시간은 보이지 않는다. */
export function WaitingPanel({ myLine, busyLine, position, adRecommendation = null }: WaitingPanelProps) {
  return (
    <>
      <ScenePanel
        label="주유소 상황"
        scene={<LineOverview myLine={myLine} busyLine={busyLine} />}
        title={busyLine ? `${busyLine}번 라인 차량을 주유하고 있습니다` : '앞 차량 순서를 처리하고 있습니다'}
        text="주유 로봇은 1대이고, 라인 두 곳을 차례로 주유합니다."
      />
      <section className={styles.task} aria-label="대기" aria-live="polite">
        <p className={`${styles.eyebrow} ${styles.warn}`}>
          <svg width="32" height="32" viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="currentColor" strokeWidth="2.2" strokeLinecap="round">
            <circle cx="12" cy="12" r="9" />
            <path d="M12 7v5l3 2" />
          </svg>
          잠시 기다려 주세요
        </p>
        <h1 className={styles.title}>앞 차량이 주유 중입니다</h1>
        <p className={styles.lead}>앞 차량 주유가 끝나면 바로 시작합니다</p>

        <div className={styles.figure} style={{ marginTop: 32 }}>
          <span className={styles.label}>대기 순서</span>
          <span className={styles.figValue}>
            <span className={styles.figNum} style={{ fontSize: 88 }}>{position}</span>
            <span className={styles.figUnit}>번째</span>
          </span>
        </div>

        {adRecommendation?.matched_ad && (
          <div style={{ marginTop: 28 }}>
            <AdRecommendationCard recommendation={adRecommendation} />
          </div>
        )}

        <div className={styles.grow} />

        <p className={styles.note} style={{ paddingTop: 28, borderTop: '1px solid var(--k-rule)' }}>
          시동을 끄고 차 안에서 기다려 주세요. 차례가 되면 이 화면에서 주문을 받습니다.
        </p>
      </section>
    </>
  );
}
