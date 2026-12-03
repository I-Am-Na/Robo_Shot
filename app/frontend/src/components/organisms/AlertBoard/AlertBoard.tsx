import { Button } from '@/components/atoms';
import { ALERT_KIND_LABEL } from '@/services/alertService';
import type { Alert } from '@/types/api';
import { formatPlate } from '@/utils/plate';
import styles from './AlertBoard.module.css';

export interface AlertBoardProps {
  /** 처리 안 된(open·acknowledged) 알림, 최근 것부터 */
  alerts: Alert[];
  /** 지금 시각 (몇 분 전 계산용) */
  now: number;
  /** 버튼을 누른 알림 id (요청 중에는 다시 못 누르게) */
  busyId?: number | null;
  onAcknowledge: (id: number) => void;
  onResolve: (id: number) => void;
}

function ago(iso: string, now: number): string {
  const t = new Date(/(?:Z|[+-]\d{2}:?\d{2})$/i.test(iso) ? iso : iso + '+09:00').getTime();
  if (Number.isNaN(t)) return '';
  const s = Math.max(0, Math.round((now - t) / 1000));
  if (s < 60) return `${s}초 전`;
  const m = Math.floor(s / 60);
  return m < 60 ? `${m}분 전` : `${Math.floor(m / 60)}시간 ${m % 60}분 전`;
}

/** 대시보드 맨 위: 관리자 호출. 알림이 없으면 아무것도 그리지 않는다. */
export function AlertBoard({ alerts, now, busyId = null, onAcknowledge, onResolve }: AlertBoardProps) {
  const openCount = alerts.filter((a) => a.status === 'open').length;

  const summary = alerts.map((a) =>
    `${a.line_num}번 라인 ${ALERT_KIND_LABEL[a.kind]} ${a.status === 'open' ? '확인 안 함' : '확인함'}`
  ).join(', ');

  return (
    <section className={alerts.length ? styles.board : styles.srOnly} aria-label="관리자 호출">
      <div role="status" className={styles.srOnly}>{summary}</div>
      <header className={styles.head} hidden={!alerts.length}>
        <span className={styles.title}>관리자 호출</span>
        <span className={styles.count}>
          {openCount > 0 ? `확인 안 함 ${openCount}건` : '모두 확인함'} · 전체 {alerts.length}건
        </span>
      </header>
      <ul className={styles.list}>
        {alerts.map((a) => {
          const urgent = a.kind !== 'help';
          const unread = a.status === 'open';
          return (
            <li
              key={a.id}
              className={`${styles.item} ${urgent ? styles.urgent : styles.help} ${unread ? styles.unread : ''}`}
            >
              <span className={styles.kind}>{ALERT_KIND_LABEL[a.kind]}</span>
              <span className={styles.where}>
                <strong>{a.line_num}번 라인</strong>
                {a.car_num && <span className={styles.plate}>{formatPlate(a.car_num)}</span>}
              </span>
              <span className={styles.message}>{a.message ?? ''}</span>
              <span className={styles.time}>
                {ago(a.created_at, now)}
                {a.status === 'acknowledged' && <em className={styles.acked}>확인함</em>}
              </span>
              <span className={styles.actions}>
                {unread && (
                  <Button onClick={() => onAcknowledge(a.id)} disabled={busyId === a.id}>
                    확인
                  </Button>
                )}
                <Button variant="secondary" onClick={() => onResolve(a.id)} disabled={busyId === a.id}>
                  완료 처리
                </Button>
              </span>
            </li>
          );
        })}
      </ul>
    </section>
  );
}
