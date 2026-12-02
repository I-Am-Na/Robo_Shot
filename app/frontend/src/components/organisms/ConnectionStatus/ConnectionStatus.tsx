import type { RobotLinkResponse } from '@/types/api';
import styles from './ConnectionStatus.module.css';

export interface ConnectionStatusProps {
  /** 대시보드가 서버 응답을 못 받는 중 */
  serverOffline: boolean;
  /** 로봇 연결 상태. 아직 모르면 null */
  robot: RobotLinkResponse | null;
}

type Tone = 'ok' | 'bad' | 'unknown';

function robotState(serverOffline: boolean, robot: RobotLinkResponse | null): { tone: Tone; text: string } {
  if (serverOffline || !robot) return { tone: 'unknown', text: '로봇 연결 확인 불가' };
  if (robot.connected) return { tone: 'ok', text: '로봇 연결 정상' };
  if (robot.message === 'never') return { tone: 'bad', text: '로봇 연결 기록 없음 (서버를 켠 뒤 한 번도 응답 없음)' };
  const sec = robot.seconds_since ?? 0;
  return { tone: 'bad', text: `로봇 연결 끊김 · 마지막 응답 ${formatAgo(sec)}` };
}

function formatAgo(sec: number): string {
  if (sec < 60) return `${Math.floor(sec)}초 전`;
  if (sec < 3600) return `${Math.floor(sec / 60)}분 전`;
  return `${Math.floor(sec / 3600)}시간 전`;
}

/** 대시보드 맨 위: 서버·로봇(server_bridge) 연결 상태 */
export function ConnectionStatus({ serverOffline, robot }: ConnectionStatusProps) {
  const r = robotState(serverOffline, robot);
  return (
    <section className={styles.bar} aria-label="연결 상태">
      <span className={`${styles.pill} ${serverOffline ? styles.bad : styles.ok}`} role={serverOffline ? 'alert' : undefined}>
        <span className={styles.dot} aria-hidden />
        {serverOffline ? '서버 연결 끊김 · 화면이 최신 상태가 아닙니다' : '서버 연결 정상'}
      </span>
      <span className={`${styles.pill} ${styles[r.tone]}`} role={r.tone === 'bad' ? 'alert' : undefined}>
        <span className={styles.dot} aria-hidden />
        {r.text}
      </span>
    </section>
  );
}
