import type { TodayStatsResponse } from '@/types/api';
import styles from './TodayStats.module.css';

export interface TodayStatsProps {
  /** 아직 못 받았으면 null (숫자를 지어내지 않는다) */
  stats: TodayStatsResponse | null;
}

const won = (n: number) => n.toLocaleString('ko-KR');

/** 대시보드 맨 위: 오늘 주유 · 결제 금액 · 주유량 · 실패 */
export function TodayStats({ stats }: TodayStatsProps) {
  const dash = stats === null;
  return (
    <section className={styles.row} aria-label="오늘 현황">
      <div className={styles.card}>
        <span className={styles.label}>오늘 주유</span>
        <span className={styles.value}>{dash ? '–' : stats.count}<span className={styles.unit}> 건</span></span>
      </div>
      <div className={styles.card}>
        <span className={styles.label}>주유 금액</span>
        <span className={styles.value}>{dash ? '–' : won(stats.amount)}<span className={styles.unit}> 원</span></span>
      </div>
      <div className={styles.card}>
        <span className={styles.label}>주유량</span>
        <span className={styles.value}>{dash ? '–' : stats.liters.toFixed(1)}<span className={styles.unit}> L</span></span>
      </div>
      <div className={styles.card}>
        <span className={styles.label}>실패</span>
        <span className={`${styles.value} ${!dash && stats.failed > 0 ? styles.warn : ''}`}>
          {dash ? '–' : stats.failed}
          <span className={styles.unit}>{dash ? ' 건' : ` 건 · ${stats.fail_rate}%`}</span>
        </span>
      </div>
    </section>
  );
}
