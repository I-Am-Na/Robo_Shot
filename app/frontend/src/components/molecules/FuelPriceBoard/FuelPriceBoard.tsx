import type { FuelPriceResponse } from '@/types/api';
import styles from './FuelPriceBoard.module.css';

export interface FuelPriceBoardProps {
  /** GET /fuel-prices 응답. 아직 못 받았으면 null */
  prices: FuelPriceResponse | null;
  /** 지금 차량의 유종: 그 칸을 강조한다 */
  fuelType?: string | null;
}

const won = (v: number) => Math.round(v).toLocaleString('ko-KR');

function updatedLabel(p: FuelPriceResponse): string {
  if (p.fetched_at) {
    const d = new Date(p.fetched_at);
    if (!Number.isNaN(d.getTime())) {
      const mm = String(d.getMonth() + 1).padStart(2, '0');
      const dd = String(d.getDate()).padStart(2, '0');
      const hh = String(d.getHours()).padStart(2, '0');
      const mi = String(d.getMinutes()).padStart(2, '0');
      return `${mm}/${dd} ${hh}:${mi} 갱신`;
    }
  }
  return p.trade_date ? `${p.trade_date.slice(5).replace('-', '/')} 기준` : '';
}

/**
 * 주유소 가격판처럼 보이는 실시간 유가 (한국석유공사 전국 평균, 서버가 1시간마다 갱신).
 * 받지 못했으면 '기본 단가'라고 그대로 밝힌다 (실시간이라고 쓰지 않는다).
 */
export function FuelPriceBoard({ prices, fuelType = null }: FuelPriceBoardProps) {
  if (!prices) return null;
  const live = prices.source === 'knoc';
  const rows: { name: string; price: number }[] = [
    { name: '휘발유', price: prices.gasoline },
    { name: '경유', price: prices.diesel },
  ];

  return (
    <section className={styles.board} aria-label={live ? '실시간 유가' : '기본 단가'}>
      <div className={styles.head}>
        <span className={`${styles.title} ${live ? '' : styles.titleOff}`}>
          {live && <span className={styles.dot} aria-hidden="true" />}
          {live ? '실시간 유가' : '기본 단가'}
        </span>
        <span className={styles.meta}>{live ? `전국 평균 · ${updatedLabel(prices)}` : '실시간 유가 연결 안 됨'}</span>
      </div>
      <dl className={styles.rows}>
        {rows.map((r) => (
          <div key={r.name} className={`${styles.row} ${fuelType === r.name ? styles.current : ''}`}>
            <dt className={styles.name}>{r.name}</dt>
            <dd className={styles.price}>
              <span className={styles.num}>{won(r.price)}</span>
              <span className={styles.unit}>원/L</span>
            </dd>
          </div>
        ))}
      </dl>
    </section>
  );
}
