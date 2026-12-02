import type { ReactNode } from 'react';
import { formatPlate } from '@/utils/plate';
import styles from './KioskHeader.module.css';

export interface KioskHeaderProps {
  lineNum: number;
  carNum?: string | null;
  /** 가운데 진행 단계 (차량이 없을 땐 비움) */
  stepper?: ReactNode;
  /** 로봇 PC 연결 상태 (GET /robot/link). 모르면 표시하지 않는다 */
  robotLink?: 'connected' | 'lost' | null;
}

/** 상단: 브랜드 · 진행 단계 · 차량 번호만 */
export function KioskHeader({ lineNum, carNum, stepper, robotLink = null }: KioskHeaderProps) {
  return (
    <header className={styles.header}>
      <div className={styles.brand}>
        <svg className={styles.mark} width="56" height="56" viewBox="0 0 56 56" aria-hidden="true">
          <circle cx="28" cy="28" r="27" fill="var(--k-sheet)" stroke="var(--k-rule)" strokeWidth="1.5" />
          <path d="M28 17c4.4 5.6 7.4 9.4 7.4 13.3a7.4 7.4 0 0 1-14.8 0c0-3.9 3-7.7 7.4-13.3z" fill="none" stroke="var(--k-ink)" strokeWidth="2.2" strokeLinejoin="round" />
        </svg>
        <span className={styles.name}>Robo-Shot</span>
        <span className={styles.line}>{lineNum}번 라인</span>
      </div>
      <div className={styles.center}>{stepper}</div>
      <div className={styles.car}>
        {robotLink && (
          <span className={`${styles.link} ${robotLink === 'lost' ? styles.linkLost : ''}`} role={robotLink === 'lost' ? 'status' : undefined}>
            <span className={styles.linkDot} aria-hidden="true" />
            {robotLink === 'connected' ? '로봇 연결됨' : '로봇 연결 끊김'}
          </span>
        )}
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
