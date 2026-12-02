import styles from './KioskOfflineBanner.module.css';

export interface KioskOfflineBannerProps {
  /** 마지막으로 서버 응답을 받은 지 (ms). 화면을 연 뒤 한 번도 못 받았으면 null */
  sinceMs: number | null;
}

/**
 * 고객 화면: 서버 연결이 끊겼을 때 작업 영역 위에 띄우는 띠.
 * 끊긴 동안 화면은 마지막 상태에 멈춰 있고, 도움 요청·긴급 정지도 서버에 닿지 않는다.
 */
export function KioskOfflineBanner({ sinceMs }: KioskOfflineBannerProps) {
  const sec = sinceMs === null ? null : Math.floor(sinceMs / 1000);
  return (
    <div className={styles.banner} role="alert">
      <span className={styles.dot} aria-hidden />
      <div className={styles.text}>
        <strong className={styles.title}>서버와 연결이 끊겼습니다{sec !== null ? ` (${sec}초 전부터)` : ''}</strong>
        <span className={styles.body}>
          화면이 최신 상태가 아닐 수 있습니다. 직원을 불러 주시고, 위험하면 현장의 비상 정지 버튼을 누르세요.
        </span>
      </div>
    </div>
  );
}
