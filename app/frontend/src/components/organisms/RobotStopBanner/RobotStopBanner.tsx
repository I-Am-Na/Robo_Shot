import { useState } from 'react';
import { Button } from '@/components/atoms';
import type { RobotStop } from '@/types/api';
import { formatPlate } from '@/utils/plate';
import styles from './RobotStopBanner.module.css';

export interface RobotStopBannerProps {
  /** 해제 전 긴급 정지. 없으면 아무것도 그리지 않는다 */
  stop: RobotStop | null;
  releasing?: boolean;
  /** 로봇 PC가 서버에 연결돼 있지 않음: 정지 명령이 로봇에 닿지 않는다 */
  robotOffline?: boolean;
  onRelease: () => void;
}

const STATUS_TEXT: Record<Exclude<RobotStop['status'], 'released'>, string> = {
  requested: '로봇 응답 기다리는 중',
  confirmed: '로봇이 멈춤을 확인함',
  failed: '로봇 정지를 확인하지 못함 · 현장 비상 정지 필요',
};

/**
 * 대시보드 맨 위: 화면 긴급 정지 중. [정지 해제]는 관리자가 현장(노즐·캡·차량)을 확인한 뒤에만.
 * 해제하면 로봇 쪽 server_bridge 가 /robo_shot/robot/reset 을 부른다.
 */
export function RobotStopBanner({ stop, releasing = false, robotOffline = false, onRelease }: RobotStopBannerProps) {
  const [confirming, setConfirming] = useState(false);
  if (!stop || stop.status === 'released') return null;

  return (
    <section className={`${styles.banner} ${stop.status === 'failed' ? styles.failed : ''}`} role="alert" aria-label="로봇 긴급 정지">
      <div className={styles.info}>
        <strong className={styles.title}>로봇 긴급 정지 중</strong>
        <span className={styles.meta}>
          {stop.line_num}번 라인에서 요청{stop.car_num ? ` · ${formatPlate(stop.car_num)}` : ''} · {STATUS_TEXT[stop.status]}
          {stop.message ? ` (${stop.message})` : ''}
        </span>
        {robotOffline && stop.status !== 'confirmed' && (
          <strong className={styles.offline}>로봇이 서버에 연결돼 있지 않아 정지 명령이 전달되지 않습니다 · 현장 비상 정지 버튼을 누르세요</strong>
        )}
      </div>
      {confirming ? (
        <div className={styles.confirm}>
          <span>노즐·캡·차량 상태를 현장에서 확인했나요?</span>
          <Button
            variant="danger"
            disabled={releasing}
            onClick={() => {
              setConfirming(false);
              onRelease();
            }}
          >
            확인했고 해제
          </Button>
          <Button variant="secondary" onClick={() => setConfirming(false)}>
            취소
          </Button>
        </div>
      ) : (
        <Button variant="secondary" disabled={releasing} onClick={() => setConfirming(true)}>
          정지 해제
        </Button>
      )}
    </section>
  );
}
