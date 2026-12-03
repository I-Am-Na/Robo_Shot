import { useCallback, useState } from 'react';
import { useNavigate } from 'react-router-dom';
import { Text } from '@/components/atoms';
import { CarSearchForm } from '@/components/molecules';
import { RobotActionHistoryList } from '@/components/organisms';
import { ApiError } from '@/services/apiClient';
import { listRobotActionsByCar } from '@/services/robotService';
import type { RobotAction } from '@/types/api';
import styles from './FuelingHistoryPage.module.css';

/** 차량번호로 로봇 주유 기록을 검색하는 화면. 행을 클릭하면 단계별 로그 상세로 이동한다. */
export function FuelingHistoryPage() {
  const navigate = useNavigate();
  const [searched, setSearched] = useState(false);
  const [actions, setActions] = useState<RobotAction[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const search = useCallback(async (carNum: string) => {
    setLoading(true);
    setError(null);
    try {
      const result = await listRobotActionsByCar(carNum);
      setActions(result);
      setSearched(true);
    } catch (err) {
      setActions([]);
      setSearched(true);
      setError(err instanceof ApiError ? err.message : '조회 중 오류가 발생했습니다.');
    } finally {
      setLoading(false);
    }
  }, []);

  return (
    <section className={styles.page}>
      <Text as="h2" size="xl" bold>
        주유 기록 조회
      </Text>
      <CarSearchForm onSearch={search} loading={loading} />

      {!searched && !loading && <Text muted>차량번호를 입력하면 주유 기록을 조회합니다.</Text>}
      {loading && <Text muted>조회 중...</Text>}
      {!loading && error && <Text muted>{error}</Text>}
      {!loading && !error && searched && (
        <RobotActionHistoryList actions={actions} onSelect={(action) => navigate(`/history/${action.id}`)} />
      )}
    </section>
  );
}
