import { useLiveMeter } from '@/hooks/useLiveMeter';
import styles from './KioskPanels.module.css';

export interface FiguresProps {
  fuelType: string | null;
  /** 결제 금액 (목표) */
  paid: number | null;
  /** 로봇이 보고한 주유 금액. 보고가 없으면 null: 숫자를 지어내지 않는다 */
  dispensed: number | null;
  /** 로봇이 보고한 주유량(L). 보고가 없으면 null */
  liters: number | null;
  /** 모의 주유 값이면 그렇다고 작게 알린다 */
  mock?: boolean;
  /** 리터 계산에 쓴 단가 안내 (예: "전국 평균 1,650원/L · 12/01 기준") */
  priceNote?: string | null;
  /** 결제 금액 대비 진행 막대 */
  showProgress?: boolean;
  /** 주유 중: 계량기처럼 끊김 없이 올라가게 */
  live?: boolean;
}

/** 주유 금액과 주유량을 가장 크게 */
export function Figures({
  fuelType,
  paid,
  dispensed,
  liters,
  mock = false,
  priceNote = null,
  showProgress = false,
  live = false,
}: FiguresProps) {
  const won = useLiveMeter(dispensed, live, paid);
  // 리터는 금액과 같은 비율(단가)로 함께 움직인다
  const litersShown =
    live && won !== null && liters !== null && dispensed ? (won * liters) / dispensed : liters;
  const pct = paid && won !== null ? Math.min(100, (won / paid) * 100) : 0;

  return (
    <div className={styles.figuresWrap}>
      <div className={styles.figures} style={{ gridTemplateColumns: 'minmax(0, 1.25fr) minmax(0, 1fr)' }}>
        <div className={styles.figure}>
          <span className={styles.label}>{fuelType ? `${fuelType} 주유 금액` : '주유 금액'}</span>
          <span className={styles.figValue}>
            <span className={`${styles.figNum} ${won === null ? styles.none : ''}`} style={{ fontSize: 88 }}>
              {won === null ? '–' : Math.round(won).toLocaleString('ko-KR')}
            </span>
            <span className={styles.figUnit}>원</span>
          </span>
          {paid !== null && (
            <span className={styles.figNote}>
              {showProgress ? `결제 ${paid.toLocaleString('ko-KR')}원 중` : `결제 금액 ${paid.toLocaleString('ko-KR')}원`}
            </span>
          )}
        </div>
        <div className={styles.figure}>
          <span className={styles.label}>주유량</span>
          <span className={styles.figValue}>
            <span className={`${styles.figNum} ${litersShown === null ? styles.none : ''}`} style={{ fontSize: 88 }}>
              {litersShown === null ? '–' : litersShown.toFixed(1)}
            </span>
            <span className={styles.figUnit}>L</span>
          </span>
          <span className={styles.figNote}>
            {liters === null
              ? '로봇이 주유량을 보내면 표시됩니다'
              : mock
                ? `모의 주유 값 (${priceNote ?? '단가로 계산'})`
                : ''}
          </span>
        </div>
      </div>
      {showProgress && (
        <div
          className={styles.fillBar}
          role="progressbar"
          aria-label="결제 금액 대비 주유 진행"
          aria-valuemin={0}
          aria-valuemax={100}
          aria-valuenow={Math.round(pct)}
        >
          <span style={{ width: `${pct}%` }} />
        </div>
      )}
    </div>
  );
}
