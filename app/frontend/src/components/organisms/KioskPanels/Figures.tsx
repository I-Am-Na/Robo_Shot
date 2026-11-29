import styles from './KioskPanels.module.css';

export interface FiguresProps {
  amount: number | null;
  fuelType: string | null;
  /** 주유량(L). 로봇이 보고하지 않으면 null: 숫자를 지어내지 않는다 */
  liters: number | null;
}

/** 금액과 주유량을 가장 크게 */
export function Figures({ amount, fuelType, liters }: FiguresProps) {
  return (
    <div className={styles.figures} style={{ gridTemplateColumns: 'minmax(0, 1.25fr) minmax(0, 1fr)' }}>
      <div className={styles.figure}>
        <span className={styles.label}>{fuelType ? `${fuelType} 주유 금액` : '주유 금액'}</span>
        <span className={styles.figValue}>
          <span className={`${styles.figNum} ${amount ? '' : styles.none}`} style={{ fontSize: 88 }}>
            {amount ? amount.toLocaleString('ko-KR') : '–'}
          </span>
          <span className={styles.figUnit}>원</span>
        </span>
      </div>
      <div className={styles.figure}>
        <span className={styles.label}>주유량</span>
        <span className={styles.figValue}>
          <span className={`${styles.figNum} ${liters === null ? styles.none : ''}`} style={{ fontSize: 88 }}>
            {liters === null ? '–' : liters.toFixed(1)}
          </span>
          <span className={styles.figUnit}>L</span>
        </span>
        {liters === null && <span className={styles.figNote}>로봇이 주유량을 보내면 표시됩니다</span>}
      </div>
    </div>
  );
}
