import type { ReactNode } from 'react';
import styles from './KioskPanels.module.css';

export type CaptionTone = 'normal' | 'warn' | 'danger';

export interface ScenePanelProps {
  /** 화면 읽기용 이름 */
  label?: string;
  scene: ReactNode;
  /** 그림 아래 상태 한 줄 (고객 언어로) */
  title: string;
  text?: string;
  tone?: CaptionTone;
  children?: ReactNode;
}

/** 왼쪽 칸: 차량·로봇 그림 + 상태 한 줄 */
export function ScenePanel({ label = '차량과 로봇', scene, title, text, tone = 'normal', children }: ScenePanelProps) {
  return (
    <section className={styles.scene} aria-label={label}>
      {scene}
      <div className={styles.caption}>
        <p key={title} className={`${styles.capTitle} ${tone === 'normal' ? '' : styles[tone]}`}>{title}</p>
        {text && <p className={styles.capText}>{text}</p>}
        {children}
      </div>
    </section>
  );
}

/** 로봇이 보고한 작업 단계 (보조 정보) */
export function RobotProgress({ robotStep, count = 7 }: { robotStep: number | null; count?: number }) {
  return (
    <div className={styles.progress}>
      <div className={styles.segs} aria-hidden="true">
        {Array.from({ length: count }, (_, i) => {
          const n = i + 1;
          const cls = robotStep === null ? '' : n < robotStep ? styles.done : n === robotStep ? styles.active : '';
          return <span key={n} className={`${styles.seg} ${cls}`} />;
        })}
      </div>
      <span>{robotStep ? `로봇 작업 ${robotStep} / ${count}` : '로봇 보고 전'}</span>
    </div>
  );
}

export function Check({ className }: { className?: string }) {
  return (
    <svg className={className} viewBox="0 0 28 28" aria-hidden="true">
      <circle cx="14" cy="14" r="13" fill="var(--k-green)" />
      <path d="M8.5 14.5l3.8 3.8 7.2-8" fill="none" stroke="var(--k-green-ink)" strokeWidth="2.6" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}
