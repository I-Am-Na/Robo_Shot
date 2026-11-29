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
