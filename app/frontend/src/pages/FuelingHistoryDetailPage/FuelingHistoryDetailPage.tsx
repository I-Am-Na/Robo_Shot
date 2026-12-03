import { useEffect, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import { Text } from '@/components/atoms';
import { RobotActionLogList } from '@/components/organisms';
import { ApiError } from '@/services/apiClient';
import { getRobotActionLogs } from '@/services/robotActionLogService';
import type { RobotActionLogListResponse } from '@/types/api';
import styles from './FuelingHistoryDetailPage.module.css';

/** 주유 건 하나의 단계별(최대 9개) 로그 상세 화면. */
export function FuelingHistoryDetailPage() {
  const { actionId } = useParams<{ actionId: string }>();
  const [data, setData] = useState<RobotActionLogListResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    const id = Number(actionId);
    if (!actionId || Number.isNaN(id)) {
      setData(null);
      setError('잘못된 주유 기록 번호입니다.');
      setLoading(false);
      return;
    }
    let active = true;
    setLoading(true);
    setError(null);
    getRobotActionLogs(id)
      .then((res) => {
        if (active) setData(res);
      })
      .catch((err) => {
        if (!active) return;
        setData(null);
        setError(err instanceof ApiError ? err.message : '조회 중 오류가 발생했습니다.');
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [actionId]);

  return (
    <section className={styles.page}>
      <Link to="/history" className={styles.back}>
        ← 목록으로
      </Link>
      {loading && <Text muted>불러오는 중...</Text>}
      {!loading && error && <Text muted>{error}</Text>}
      {!loading && !error && data?.action && <RobotActionLogList action={data.action} logs={data.logs} />}
      {!loading && !error && !data?.action && <Text muted>해당 주유 기록을 찾을 수 없습니다.</Text>}
    </section>
  );
}
