import { RobotScene } from '@/components/organisms/RobotScene';
import styles from './KioskPanels.module.css';
import { ScenePanel } from './ScenePanel';

export function IdlePanel({ lineNum }: { lineNum: number }) {
  return (
    <>
      <ScenePanel
        scene={<RobotScene pose="rest" carPresent={false} door="closed" label="라인이 비어 있고, 로봇 팔은 대기 자세입니다" />}
        title="로봇이 다음 차량을 기다리고 있습니다"
      />
      <section className={styles.task} aria-label="안내">
        <h1 className={styles.title}>{lineNum}번 라인 정지선에 맞춰 차를 세워 주세요</h1>
        <p className={styles.lead}>카메라가 차량 번호와 정차 위치를 확인하면 주문 화면이 열립니다.</p>
        <div className={styles.grow} />
        <p className={styles.note} style={{ paddingTop: 28, borderTop: '1px solid var(--k-rule)' }}>
          정차 → 유종·금액 선택 → QR 결제 → 로봇 주유 → 출발
        </p>
      </section>
    </>
  );
}
