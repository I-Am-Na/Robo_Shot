import type { FuelPriceResponse } from '@/types/api';
import styles from './PriceCard.module.css';

export interface PriceCardProps {
  prices: FuelPriceResponse | null;
}

/** 대시보드 오른쪽: 지금 모의 주유에 쓰는 단가 (한국석유공사 전국 평균, 없으면 기본 단가) */
export function PriceCard({ prices }: PriceCardProps) {
  const source = !prices ? '불러오는 중' : prices.source === 'knoc' ? `한국석유공사${prices.trade_date ? ` · ${prices.trade_date.slice(5).replace('-', '/')} 기준` : ''}` : '기본 단가';
  const row = (name: string, v: number | undefined) => (
    <div className={styles.cell}>
      <span className={styles.name}>{name}</span>
      <span className={styles.price}>
        {v === undefined ? '–' : Math.round(v).toLocaleString('ko-KR')}
        <span className={styles.unit}> 원/L</span>
      </span>
    </div>
  );
  return (
    <section className={styles.card} aria-label="실시간 유가">
      <div className={styles.head}>
        <h2 className={styles.title}>실시간 유가</h2>
        <span className={styles.meta}>{source}</span>
      </div>
      <div className={styles.grid}>
        {row('휘발유', prices?.gasoline)}
        {row('경유', prices?.diesel)}
      </div>
    </section>
  );
}
