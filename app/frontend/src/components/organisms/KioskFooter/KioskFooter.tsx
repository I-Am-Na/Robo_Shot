import type { ReactNode } from 'react';
import styles from './KioskFooter.module.css';

export interface KioskFooterProps {
  /** 음성 안내가 아직 꺼져 있으면 켜는 방법을 알려준다 */
  voiceReady: boolean;
  onHelp: () => void;
  onEmergency: () => void;
  /** 긴급 정지 화면: 버튼 대신 안내만 (관리자 호출은 화면 가운데에 크게) */
  emergency?: boolean;
  /** 왼쪽 끝에 크게 보여줄 것 (실시간 유가 가격판) */
  board?: ReactNode;
  /** 관리자 호출 상태 안내. 있으면 작은 안내 문구 대신 눈에 띄게 보여준다 */
  notice?: { tone: 'wait' | 'ok'; text: string } | null;
}

const STOP_NOTE = '화면의 긴급 정지는 로봇에 정지를 요청합니다. 현장의 비상 정지 장치를 대신하지 않습니다.';

/** 하단: 실시간 유가 · 안내 · 도움 요청 · 긴급 정지. 모든 정상 화면에서 같은 자리. */
export function KioskFooter({ voiceReady, onHelp, onEmergency, emergency, board, notice = null }: KioskFooterProps) {
  return (
    <footer className={styles.footer}>
      {board}
      {notice ? (
        <span className={`${styles.notice} ${notice.tone === 'ok' ? styles.noticeOk : ''}`} role="status" aria-live="polite">
          <span className={styles.noticeDot} aria-hidden="true" />
          {notice.text}
        </span>
      ) : (
        <span className={styles.note}>{voiceReady || emergency ? STOP_NOTE : '화면을 한 번 누르면 음성 안내가 켜집니다.'}</span>
      )}
      {!emergency && (
        <div className={styles.actions}>
          <button type="button" className={styles.help} onClick={onHelp}>
            도움 요청
          </button>
          <button type="button" className={styles.stop} onClick={onEmergency}>
            <svg width="22" height="22" viewBox="0 0 22 22" aria-hidden="true">
              <rect x="2" y="2" width="18" height="18" rx="4" fill="currentColor" />
            </svg>
            긴급 정지
          </button>
        </div>
      )}
    </footer>
  );
}
