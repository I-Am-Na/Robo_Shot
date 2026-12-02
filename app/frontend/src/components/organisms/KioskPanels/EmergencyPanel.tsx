import { RobotScene } from '@/components/organisms/RobotScene';
import { doorFor, poseFor } from './robotSteps';
import styles from './KioskPanels.module.css';
import { ScenePanel } from './ScenePanel';

export interface EmergencyPanelProps {
  robotStep: number | null;
  amount: number | null;
  /** 로봇이 정지 서비스에 success=true 로 응답했는지 (서버 robot_stop.status=confirmed) */
  stopConfirmed: boolean;
  /** 정지를 확인하지 못함: 서버에 못 보냈거나 로봇이 정지 실패를 응답 → 현장 비상 정지 안내 */
  stopFailed?: boolean;
  /** 로봇의 정지 응답 메시지 */
  stopMessage?: string | null;
  onCallAdmin?: () => void;
  /** 관리자 호출 상태: none(아직) | open(알림 감) | acknowledged(관리자 확인) */
  adminStatus?: 'none' | 'open' | 'acknowledged';
  /** 개발 모드: 정지 상태 해제 */
  onRetry?: () => void;
  onRelease?: () => void;
}

const DONTS = ['차에서 내리지 마세요', '노즐을 직접 빼지 마세요', '시동을 걸거나 출발하지 마세요'];

function nozzleText(robotStep: number | null): string {
  if (robotStep === null) return '로봇 보고가 없어 노즐 위치를 알 수 없습니다.';
  // 5 노즐 넣기 ~ 7 노즐 반납 사이에는 노즐이 주유구에 들어가 있을 수 있다
  if (robotStep >= 5 && robotStep <= 7) return '노즐이 주유구에 연결된 상태입니다.';
  return '노즐은 주유구에 연결되어 있지 않습니다.';
}

/** 긴급 정지 (빨강). 로봇 응답이 없으면 '멈췄다'고 쓰지 않는다. */
const ADMIN_LABEL = {
  none: '관리자 호출',
  open: '관리자에게 알렸습니다 · 잠시 기다려 주세요',
  acknowledged: '관리자가 확인했습니다 · 곧 도착합니다',
} as const;

export function EmergencyPanel({
  robotStep,
  amount,
  stopConfirmed,
  stopFailed = false,
  stopMessage = null,
  onCallAdmin,
  adminStatus = 'none',
  onRetry,
  onRelease,
}: EmergencyPanelProps) {
  return (
    <>
      <ScenePanel
        label="정지한 위치"
        scene={<RobotScene pose={poseFor(robotStep)} carPresent door={doorFor(robotStep, false)} tone="stop" label="로봇 팔이 멈춘 위치" />}
        title={stopConfirmed ? '로봇이 멈췄습니다' : stopFailed ? '로봇 정지를 확인하지 못했습니다' : '로봇의 정지 응답을 기다리고 있습니다'}
        text={`${nozzleText(robotStep)}${amount ? ` 결제 금액 ${amount.toLocaleString('ko-KR')}원.` : ''}`}
        tone="danger"
      />

      <section className={styles.task} aria-label="긴급 정지 안내" role="alert">
        <p className={`${styles.eyebrow} ${styles.danger}`}>
          <svg width="32" height="32" viewBox="0 0 32 32" aria-hidden="true">
            <path d="M10 1h12l9 9v12l-9 9H10l-9-9V10z" fill="currentColor" />
            <rect x="9" y="14" width="14" height="4" rx="1.5" fill="var(--k-danger-ink)" />
          </svg>
          긴급 정지
        </p>
        <h1 className={styles.title}>
          {stopConfirmed ? '로봇이 동작을 멈췄습니다.' : stopFailed ? '현장의 비상 정지 버튼을 누르세요.' : '정지를 요청했습니다.'}
        </h1>
        <p className={styles.lead}>
          {stopFailed
            ? `화면 정지가 로봇에 확인되지 않았습니다${stopMessage ? ` (${stopMessage})` : ''}.`
            : '다시 시작하려면 관리자 확인이 필요합니다.'}
        </p>

        <ul className={styles.list} style={{ marginTop: 32 }}>
          {DONTS.map((t) => (
            <li key={t}>
              <svg width="36" height="36" viewBox="0 0 24 24" aria-hidden="true" fill="none" stroke="var(--k-danger)" strokeWidth="2.2" strokeLinecap="round">
                <circle cx="12" cy="12" r="9" />
                <path d="M8 8l8 8" />
              </svg>
              {t}
            </li>
          ))}
        </ul>

        <div className={styles.grow} />

        <button
          type="button"
          className={styles.primary}
          style={{ width: '100%' }}
          onClick={onCallAdmin}
          aria-live="polite"
          disabled={adminStatus === 'acknowledged'}
        >
          {ADMIN_LABEL[adminStatus]}
        </button>
        {onRetry && <button type="button" onClick={onRetry}>정지 요청 다시 보내기</button>}
        {onRelease && (
          <button type="button" className={styles.devBtn} onClick={onRelease}>
            정지 해제 (개발 모드)
          </button>
        )}
      </section>
    </>
  );
}
