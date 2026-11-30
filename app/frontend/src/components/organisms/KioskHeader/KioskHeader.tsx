import type { ReactNode } from 'react';
import { formatPlate } from '@/utils/plate';
import styles from './KioskHeader.module.css';

export interface KioskHeaderProps {
  lineNum: number;
  carNum?: string | null;
  /** 가운데 진행 단계 (차량이 없을 땐 비움) */
  stepper?: ReactNode;
}

/** 상단: 브랜드 · 진행 단계 · 차량 번호만 */
export function KioskHeader({ lineNum, carNum, stepper }: KioskHeaderProps) {
  return (
    <header className={styles.header}>
      <div className={styles.brand}>
        <svg className={styles.mark} width="44" height="44" viewBox="0 0 44 44" aria-hidden="true">
          <rect x="2" y="2" width="40" height="40" rx="11" fill="var(--k-green)" />
          <path d="M22 9c5 7 9 11.5 9 16.5a9 9 0 0 1-18 0C13 20.5 17 16 22 9z" fill="var(--k-yellow)" />
        </svg>
        <span className={styles.name}>Robo-Shot</span>
        <span className={styles.line}>{lineNum}번 라인</span>
      </div>
      <div className={styles.center}>{stepper}</div>
      <div className={styles.car}>
        {carNum && (
          <span key={carNum} className={styles.appear}>
            <span className={styles.carLabel}>차량</span>
            <span className={styles.plate}>{formatPlate(carNum)}</span>
          </span>
        )}
      </div>
    </header>
  );
}
