import { Badge, Text } from '@/components/atoms';
import type { BadgeTone } from '@/components/atoms';
import type { RobotAction } from '@/types/api';
import styles from './RobotActionHistoryList.module.css';

export interface RobotActionHistoryListProps {
  actions: RobotAction[];
  /** 행을 클릭(또는 Enter)하면 그 기록을 전달한다 */
  onSelect: (action: RobotAction) => void;
}

const STATUS_LABEL: Record<string, { label: string; tone: BadgeTone }> = {
  requested: { label: '요청됨', tone: 'neutral' },
  running: { label: '진행 중', tone: 'warning' },
  succeeded: { label: '성공', tone: 'success' },
  failed: { label: '실패', tone: 'danger' },
  canceled: { label: '취소됨', tone: 'neutral' },
  rejected: { label: '거부됨', tone: 'neutral' },
};

function StatusBadge({ status }: { status: string }) {
  const known = STATUS_LABEL[status];
  return <Badge tone={known?.tone ?? 'neutral'}>{known?.label ?? status}</Badge>;
}

function formatTime(iso: string | null) {
  if (!iso) return '-';
  return new Date(iso).toLocaleString('ko-KR', { hour12: false });
}

function formatWon(amount: number) {
  return `${amount.toLocaleString('ko-KR')}원`;
}

/** 차량의 로봇 주유 실행 기록 목록. 행을 클릭하면 onSelect로 단계별 로그 상세를 요청한다. */
export function RobotActionHistoryList({ actions, onSelect }: RobotActionHistoryListProps) {
  if (actions.length === 0) {
    return (
      <div className={styles.empty}>
        <Text muted>조회된 주유 기록이 없습니다.</Text>
      </div>
    );
  }

  return (
    <div className={styles.wrapper}>
      <table className={styles.table}>
        <thead>
          <tr>
            <th>차량번호</th>
            <th>라인</th>
            <th>유종</th>
            <th>금액</th>
            <th>상태</th>
            <th>시작 시각</th>
          </tr>
        </thead>
        <tbody>
          {actions.map((action) => (
            <tr
              key={action.id}
              className={styles.row}
              tabIndex={0}
              onClick={() => onSelect(action)}
              onKeyDown={(e) => {
                if (e.key === 'Enter') onSelect(action);
              }}
            >
              <td className={styles.carNum}>{action.car_num}</td>
              <td>{action.line_num}번</td>
              <td>{action.fuel_type}</td>
              <td className={styles.muted}>{formatWon(action.amount)}</td>
              <td>
                <StatusBadge status={action.status} />
              </td>
              <td className={styles.muted}>{formatTime(action.started_at ?? action.created_at)}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
