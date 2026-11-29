import { STEP_LABELS } from '@/utils/kioskStage';
import styles from './KioskStepper.module.css';

export type StepperMode = 'normal' | 'hold' | 'stop';

export interface KioskStepperProps {
  /** 지금 단계 1~6. 7이면 모두 완료, 0이면 아무것도 시작 안 함 */
  current: number;
  /** hold: 지금 단계가 대기(주황) / stop: 지금 단계에서 멈춤(빨강) */
  mode?: StepperMode;
}

/** 상단의 간결한 진행 단계. 지금 단계만 색으로 표시한다. */
export function KioskStepper({ current, mode = 'normal' }: KioskStepperProps) {
  return (
    <nav aria-label="주유 진행 단계">
      <ol className={styles.steps}>
        {STEP_LABELS.map((label, i) => {
          const n = i + 1;
          const state = n < current ? 'done' : n === current ? (mode === 'normal' ? 'active' : mode) : 'todo';
          return (
            <li key={label} className={styles[state]} aria-current={n === current ? 'step' : undefined}>
              {state === 'done' ? (
                <svg className={styles.check} viewBox="0 0 20 20" aria-label="완료">
                  <path d="M4.5 10.5l3.5 3.5 7.5-8" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" />
                </svg>
              ) : (
                <span className={styles.num}>{n}</span>
              )}
              <span>{label}</span>
            </li>
          );
        })}
      </ol>
    </nav>
  );
}
