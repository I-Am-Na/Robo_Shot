import { Badge, Text } from '@/components/atoms';
import type { BadgeTone } from '@/components/atoms';
import type { RobotAction, RobotActionLog } from '@/types/api';
import styles from './RobotActionLogList.module.css';

export interface RobotActionLogListProps {
  action: RobotAction;
  logs: RobotActionLog[];
}

/** 정상 완료 시 기록되는 전체 단계 수 */
const STEP_COUNT = 9;

const ACTION_STATUS_LABEL: Record<string, { label: string; tone: BadgeTone }> = {
  requested: { label: '요청됨', tone: 'neutral' },
  running: { label: '진행 중', tone: 'warning' },
  succeeded: { label: '성공', tone: 'success' },
  failed: { label: '실패', tone: 'danger' },
  canceled: { label: '취소됨', tone: 'neutral' },
  rejected: { label: '거부됨', tone: 'neutral' },
};

const LOG_STATUS_LABEL: Record<RobotActionLog['status'], { label: string; tone: BadgeTone }> = {
  succeeded: { label: '성공', tone: 'success' },
  failed: { label: '실패', tone: 'danger' },
};

function formatTime(iso: string | null) {
  if (!iso) return '-';
  return new Date(iso).toLocaleString('ko-KR', { hour12: false });
}

function formatWon(amount: number) {
  return `${amount.toLocaleString('ko-KR')}원`;
}

/** 주유 건 요약 + 단계별(최대 9개) 로그. 데이터는 props로만 받는다. */
export function RobotActionLogList({ action, logs }: RobotActionLogListProps) {
  const statusInfo = ACTION_STATUS_LABEL[action.status];

  return (
    <div className={styles.wrapper}>
      <section className={styles.summary}>
        <div className={styles.summaryHead}>
          <Text as="h2" size="xl" bold>
            {action.car_num}
          </Text>
          <Badge tone={statusInfo?.tone ?? 'neutral'}>{statusInfo?.label ?? action.status}</Badge>
        </div>
        <div className={styles.summaryDetails}>
          <Text size="sm" muted>
            {action.line_num}번 라인 · {action.fuel_type} · {formatWon(action.amount)}
          </Text>
          <Text size="sm" muted>
            {formatTime(action.started_at ?? action.created_at)}
          </Text>
        </div>
      </section>

      {logs.length === 0 ? (
        <div className={styles.empty}>
          <Text muted>기록된 단계 로그가 없습니다.</Text>
        </div>
      ) : (
        <>
          <ol className={styles.steps}>
            {logs.map((log) => {
              const logStatus = LOG_STATUS_LABEL[log.status];
              return (
                <li key={log.id} className={styles.step}>
                  <div className={styles.stepHead}>
                    <span className={styles.stepSeq}>
                      {log.step_seq}/{STEP_COUNT}
                    </span>
                    <Text bold>{log.step_name}</Text>
                    <Badge tone={logStatus?.tone ?? 'neutral'}>{logStatus?.label ?? log.status}</Badge>
                    <span className={styles.stepTime}>{formatTime(log.completed_at)}</span>
                  </div>
                  {log.status === 'failed' && log.message && (
                    <Text size="sm" muted>
                      {log.message}
                    </Text>
                  )}
                </li>
              );
            })}
          </ol>
          {logs.length < STEP_COUNT && (
            <Text size="sm" muted>
              총 {logs.length}개 단계가 기록됨 (전체 {STEP_COUNT}단계 중)
            </Text>
          )}
        </>
      )}
    </div>
  );
}
